"""A figure document's build command (limn.builds.figure.command_build; docs/adr/0059-figure-document-builds.md).

The instance owner may give a figure document one executable of the manuscript tree; a rebuild runs it - no shell, no
arguments, in the document folder, standard input closed, the server's environment without its GIT_* variables, within
the build timeout and under the document's build lock - and then imports the map and PDF it left by the usual rules.
The command here is a stand-in shell script that copies a prepared pair into place, and pdftoppm is stood in for
(helpers_figure.fake_poppler), so neither a figure toolchain nor Poppler is needed.

Run: uv run pytest -q src/limn/builds/tests/test_figure_command.py
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from limn.administration import serve_documents as startup_documents
from limn.builds import build_history_store, document_store, figure, page_folder_store, page_publication_service
from limn.builds.answer import BUILD_FAILURES, build_failure_log
from limn.builds.service import BuildRequests
from limn.builds.values import BuildBusy, BuildFailed, BuildOk, BuildSkipped, BuildStarted, BuildUnchanged
from limn.platform.git import git_env
from limn.runtime.documents import Doc, RunPaths

from helpers import MINI_PDF, ApplicationFixture, Base, figure_map, map_bytes, ps, req, split_resp
from helpers_figure import fake_poppler

OTHER_PDF = MINI_PDF.replace(b"Reviewer one", b"Reviewer two")  # the same size, other bytes

# The stand-in command's last line: copy the pair staged under figs/src/ to where the map is registered (figs/out/),
# relative to its working folder - so a command run anywhere but the document folder fails.
COPY_STAGED = "cp src/next.pdf out/figures.pdf && cp src/next.limnmap.json out/figures.limnmap.json\n"
# The same in a fresh clone of a repository that commits no renders: the output folder is made by the command.
RENDER_FRESH = "mkdir -p out\n" + COPY_STAGED

# Git with a fixed identity and nothing from the account's own configuration that could stop a commit (a signing key, a
# hooks folder): the tests' repositories commit for real.
GIT_SETTINGS = ("user.name=t", "user.email=t@example.invalid", "commit.gpgsign=false", "core.hooksPath=/dev/null")
GIT_ISOLATED = tuple(arg for setting in GIT_SETTINGS for arg in ("-c", setting))
# A stand-in command's first line that moves the manuscript's HEAD as a pull landing during the run would.
MOVE_HEAD = "git %s commit --allow-empty -q -m moved\n" % " ".join(GIT_ISOLATED)

# When the hanging stand-in's background `sleep` would end on its own; the timeout test must come back long before
# (GENEROUS_WAIT), which it does only if the timeout killed the whole process group and not just the script's shell.
HANG_ENDS = 120
GENEROUS_WAIT = 60
HANG_TIMEOUT = 1


class CommandTree(unittest.TestCase):
    """figs/out/figures.limnmap.json and the PDF it names under a manuscript, served as figure document fig (folder
    figs/) with build command figs/build.sh, a build service over it and a fake pdftoppm; no server."""

    def setUp(self):
        """A temporary manuscript with figs/out and figs/src, document fig with its command, and the build service."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.ms = self.root / "ms"
        self.figs = self.ms / "figs"
        for sub in ("out", "src"):
            (self.figs / sub).mkdir(parents=True)
        self.script = self.figs / "build.sh"
        paths = RunPaths(self.ms, self.ms / "main.tex", self.root / "state")
        self.doc = Doc(
            "fig",
            "그림",
            "figure",
            self.figs,
            self.figs / "out" / "figures.limnmap.json",
            paths=paths,
            build_command=Path("figs/build.sh"),
        )
        self.doc.dir.mkdir(parents=True)
        self.settings = SimpleNamespace(state=self.root / "state", dpi=72, timeout=5, git_pull=False)
        self.requests = BuildRequests(
            lambda: self.settings, lambda: {}, lambda: [self.doc], lambda: "T", build_failure_log
        )
        fake_poppler(self, self.root)

    def git(self, *args: str) -> str:
        """Run git in the manuscript with GIT_ISOLATED and the server's git environment (limn.platform.git.git_env);
        its output, stripped."""
        done = subprocess.run(
            ["git", "-C", str(self.ms), *GIT_ISOLATED, *args],
            capture_output=True,
            text=True,
            env=git_env(),
            check=True,
            timeout=30,
        )
        return done.stdout.strip()

    def git_repository(self) -> str:
        """Make the manuscript a real Git repository with one commit (git is required); its short HEAD."""
        if shutil.which("git") is None:
            self.skipTest("git not available")
        self.git("init", "-q")
        self.git("commit", "--allow-empty", "-q", "-m", "start")
        return self.head()

    def head(self) -> str:
        """The short commit the manuscript has checked out, spelled as head.txt records it."""
        return self.git("rev-parse", "--short", "HEAD")

    def command(self, body: str) -> None:
        """Write figs/build.sh as a /bin/sh script running body, executable."""
        self.script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        self.script.chmod(0o755)

    def stage(self, pdf: bytes) -> None:
        """Put a render of pdf where the stand-in command copies from: figs/src/next.pdf and a map describing it."""
        (self.figs / "src" / "next.pdf").write_bytes(pdf)
        (self.figs / "src" / "next.limnmap.json").write_bytes(map_bytes(figure_map(pdf)))

    def wait_for(self, path: Path) -> None:
        """Wait (at most 10 s) until the command has written path - it has started."""
        deadline = time.monotonic() + 10
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(path.exists(), "the command never started")

    def place(self, pdf: bytes) -> None:
        """Write a render of pdf where the map is registered (figs/out/), as if the repository had rendered it, the map
        stamped later than any earlier write so the watch sees the change."""
        out = self.figs / "out"
        (out / "figures.pdf").write_bytes(pdf)
        (out / "figures.limnmap.json").write_bytes(map_bytes(figure_map(pdf)))
        later = time.time() + 5
        os.utime(out / "figures.limnmap.json", (later, later))

    def on_screen(self) -> bytes:
        """The PDF bytes of the page directory on screen."""
        return (document_store.cur_pages(self.doc) / "figures.pdf").read_bytes()

    def first_build(self) -> BuildOk:
        """A command that renders MINI_PDF, built once: the screen holds that render (seq 1)."""
        self.stage(MINI_PDF)
        self.command("echo rendered v1\n" + COPY_STAGED)
        res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildOk)
        return res


class Runs(CommandTree):
    """A rebuild runs the command and imports what it left; whatever goes wrong leaves the screen as it was."""

    def test_a_command_that_succeeds_puts_its_render_on_screen_with_its_output(self):
        """The pair the command left is imported: BuildOk, the screen holds its PDF, and the build's log - in the build
        state and the history's last entry - is the command's output."""
        res = self.first_build()
        self.assertEqual(self.on_screen(), MINI_PDF)
        self.assertIn("rendered v1", res.log)
        snap = document_store.state_snapshot(self.doc)
        self.assertEqual((snap["state"], snap["seq"], snap["phase"]), ("ok", 1, None))
        self.assertIn("rendered v1", snap["log_tail"])
        self.assertIn("rendered v1", build_history_store.load_builds(self.doc)["last"]["log_tail"])

    def test_a_command_that_fails_keeps_the_previous_import_and_records_its_exit_and_output(self):
        """A non-zero exit: BuildFailed figure_build with the exit status and the command's last lines, recorded as a
        failed build (seq 2) whose log is the failure text then the output; the screen keeps the earlier render even
        though the command left a new agreeing pair behind."""
        first = self.first_build()
        self.stage(OTHER_PDF)
        self.command(COPY_STAGED + "echo boom >&2\nexit 3\n")
        res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual((res.kind, res.detail, res.output), ("figure_build", "exit 3", "boom"))
        self.assertEqual((document_store.cur_pages(self.doc).name, self.on_screen()), (first.build, MINI_PDF))
        snap = document_store.state_snapshot(self.doc)
        self.assertEqual((snap["state"], snap["seq"]), ("fail", 2))
        self.assertEqual(snap["log_tail"], BUILD_FAILURES["figure_build"].format(detail="exit 3") + "\nboom")

    def test_a_command_that_outlasts_the_timeout_is_killed_with_its_process_group(self):
        """A command whose child outlives the build timeout: BuildFailed timeout with what it printed and the timeout
        note, long before the child would end - a timeout that killed only the script's shell would leave the child
        holding the output pipe. The screen keeps the earlier render."""
        first = self.first_build()
        self.settings.timeout = HANG_TIMEOUT
        self.command("echo started\nsleep %d &\nwait\n" % HANG_ENDS)
        began = time.monotonic()
        res = self.requests.build_all(self.doc)
        self.assertLess(time.monotonic() - began, GENEROUS_WAIT, "the timeout did not kill the process group")
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual((res.kind, res.detail), ("timeout", ""))
        self.assertIn("started", res.output)
        self.assertIn("[시간 초과 %d초" % HANG_TIMEOUT, res.output)
        self.assertEqual(document_store.cur_pages(self.doc).name, first.build)

    def test_a_command_whose_files_do_not_agree_fails_figure_unready_and_settles_nothing(self):
        """The command succeeds but leaves a map describing another PDF: BuildFailed figure_unready with the deferral and
        the output, the screen kept, and the watch's signature untouched - the watch still looks at the files."""
        first = self.first_build()
        settled = figure.settled_signature(self.doc)
        (self.figs / "src" / "next.pdf").write_bytes(OTHER_PDF)
        (self.figs / "src" / "next.limnmap.json").write_bytes(map_bytes(figure_map(b"a pdf never written")))
        self.command("echo half\n" + COPY_STAGED)
        res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual(res.kind, "figure_unready")
        self.assertTrue(res.detail.startswith("pdf_mismatch: "), res.detail)
        self.assertEqual(res.output, "half")
        self.assertEqual(
            (document_store.cur_pages(self.doc).name, figure.settled_signature(self.doc)), (first.build, settled)
        )

    def test_a_command_that_left_the_pair_on_screen_is_an_unchanged_rebuild_unless_forced(self):
        """The command leaves the very pair already on screen: BuildUnchanged - no render, no new seq, state ok with
        unchanged true. A forced rebuild imports the same pair again as a new build."""
        first = self.first_build()
        res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildUnchanged)
        self.assertEqual((res.build, res.pages), (first.build, 1))
        snap = document_store.state_snapshot(self.doc)
        self.assertEqual((snap["state"], snap["seq"], snap["unchanged"]), ("ok", 1, True))
        forced = self.requests.build_all(self.doc, force=True)
        self.assertIsInstance(forced, BuildOk)
        self.assertNotEqual(forced.build, first.build)
        self.assertEqual(document_store.state_snapshot(self.doc)["seq"], 2)

    def test_a_forced_rebuild_draws_every_page_again(self):
        """Whatever the last render drew, a forced one is given no image to take over; the next plain one is."""
        self.first_build()
        given: list[bool] = []
        with mock.patch.object(
            page_publication_service, "same_pages", lambda now, last, folders: given.append(last is not None) or []
        ):
            self.requests.build_all(self.doc, force=True)
            self.stage(b"%PDF-1.4 another")
            self.requests.build_all(self.doc)
        self.assertEqual(given, [False, True])

    def test_a_command_that_is_no_longer_runnable_fails_figure_build_without_running(self):
        """The file lost its execute bit, or became a link out of the tree, after the instance started: checked again
        right before it runs, it is BuildFailed figure_build naming the path, and nothing ran (no output)."""
        self.first_build()
        outside = self.root / "outside.sh"
        outside.write_text("#!/bin/sh\necho ran\n", encoding="utf-8")
        outside.chmod(0o755)
        for name, breaks in (
            ("not executable", lambda: self.script.chmod(0o644)),
            ("leaves the tree", lambda: (self.script.unlink(), self.script.symlink_to(outside))),
        ):
            with self.subTest(name):
                breaks()
                res = self.requests.build_all(self.doc)
                self.assertIsInstance(res, BuildFailed)
                self.assertEqual(res.kind, "figure_build")
                self.assertIn("figs/build.sh", res.detail)
                self.assertIsNone(res.output)

    def test_a_command_that_cannot_start_fails_figure_build(self):
        """An executable file the system cannot run (an unknown interpreter): BuildFailed figure_build saying it could
        not start."""
        self.script.write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
        self.script.chmod(0o755)
        res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual(res.kind, "figure_build")
        self.assertIn("could not start", res.detail)

    def test_the_phase_reads_figure_build_while_the_command_runs(self):
        """GET /api/build's phase is figure_build while the command runs, and the build ends ok once it is done."""
        self.stage(MINI_PDF)
        self.command("echo run >> runs.txt\nwhile [ ! -f go ]; do sleep 0.02; done\n" + COPY_STAGED)
        self.assertIsInstance(self.requests.build_async(self.doc), BuildStarted)
        try:
            self.wait_for(self.figs / "runs.txt")
            phase = document_store.state_snapshot(self.doc)["phase"]
        finally:
            (self.figs / "go").touch()
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        self.assertEqual(phase, figure.COMMAND_PHASE)
        self.assertEqual(document_store.state_snapshot(self.doc)["state"], "ok")


class Contract(CommandTree):
    """What the command is given: its resolved path alone as argv, the document folder, closed standard input, and the
    server's environment without GIT_* variables (PATH and HOME stay)."""

    def test_the_command_runs_without_arguments_in_the_document_folder_with_closed_input_and_no_git_variables(self):
        """The stand-in records $0, $#, its folder, its environment and whether a read finds end of input at once."""
        record = self.root / "record"
        record.mkdir()
        self.stage(MINI_PDF)
        self.command(
            'out="$LIMN_TEST_RECORD"\n'
            'printf %s "$0" > "$out/argv0"; printf %s "$#" > "$out/argc"; pwd -P > "$out/cwd"\n'
            'env > "$out/env"\n'
            'if read -r line; then echo got > "$out/stdin"; else echo eof > "$out/stdin"; fi\n' + COPY_STAGED
        )
        server_env = {
            "LIMN_TEST_RECORD": str(record),
            "GIT_DIR": str(self.root / "elsewhere.git"),
            "GIT_WORK_TREE": str(self.root),
            "LIMN_TEST_KEPT": "kept",
        }
        with mock.patch.dict(os.environ, server_env):
            self.assertIsInstance(self.requests.build_all(self.doc), BuildOk)
        read = {name: (record / name).read_text(encoding="utf-8").strip() for name in ("argv0", "argc", "cwd", "stdin")}
        self.assertEqual(
            read, {"argv0": str(self.script.resolve()), "argc": "0", "cwd": str(self.figs.resolve()), "stdin": "eof"}
        )
        names = {line.split("=", 1)[0] for line in (record / "env").read_text(encoding="utf-8").splitlines()}
        self.assertFalse({"GIT_DIR", "GIT_WORK_TREE"} & names)
        self.assertTrue({"PATH", "HOME", "LIMN_TEST_KEPT"} <= names)

    def test_a_link_to_a_command_inside_the_tree_runs_the_file_it_names(self):
        """figs/build.sh may be a link to another executable of the tree; the resolved path is what runs."""
        record = self.root / "argv0"
        real = self.figs / "tools" / "render.sh"
        real.parent.mkdir()
        real.write_text('#!/bin/sh\nprintf %s "$0" > "$LIMN_TEST_ARGV0"\n' + COPY_STAGED, encoding="utf-8")
        real.chmod(0o755)
        self.script.symlink_to(real)
        self.stage(MINI_PDF)
        with mock.patch.dict(os.environ, {"LIMN_TEST_ARGV0": str(record)}):
            self.assertIsInstance(self.requests.build_all(self.doc), BuildOk)
        self.assertEqual(record.read_text(encoding="utf-8"), str(real.resolve()))

    def test_the_output_tail_keeps_the_last_lines(self):
        """output_tail keeps the last OUTPUT_TAIL_LINES lines and at most OUTPUT_TAIL_CHARS characters of them."""
        many = "\n".join("line %d" % i for i in range(100))
        self.assertEqual(figure.output_tail(many).splitlines(), ["line %d" % i for i in range(60, 100)])
        wide = "\n".join("x" * 500 for _ in range(20))
        self.assertEqual(len(figure.output_tail(wide)), figure.OUTPUT_TAIL_CHARS)


class OneAtATime(CommandTree):
    """A command build is one tracked build of its document: while it runs, no other build of that document starts and
    the watch reads nothing; the command never runs twice at once."""

    def test_a_running_command_turns_every_other_build_of_the_document_away(self):
        """While a started command waits, a rebuild (now or in the background), a startup build and the watch's tick
        are all turned away (BuildBusy, or the tick starting nothing); the command ran exactly once."""
        runs = self.figs / "runs.txt"
        self.stage(MINI_PDF)
        self.command("echo run >> runs.txt\nwhile [ ! -f go ]; do sleep 0.02; done\n" + COPY_STAGED)
        self.assertIsInstance(self.requests.build_async(self.doc), BuildStarted)
        try:
            self.wait_for(runs)
            self.assertIsInstance(self.requests.build_all(self.doc), BuildBusy)
            self.assertIsInstance(self.requests.build_async(self.doc, force=True), BuildBusy)
            self.assertIsInstance(self.requests.init_doc(self.doc, no_build=False, wait=True), BuildBusy)
            self.assertFalse(self.requests.refresh_watched(self.doc))
        finally:
            (self.figs / "go").touch()
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        self.assertEqual(runs.read_text(encoding="utf-8"), "run\n")
        self.assertEqual(self.on_screen(), MINI_PDF)

    def test_two_rebuilds_at_the_same_moment_run_the_command_once(self):
        """Two threads rebuild at once: one builds, the other is BuildBusy, and the command ran once."""
        self.stage(MINI_PDF)
        self.command("echo run >> runs.txt\nsleep 0.3\n" + COPY_STAGED)
        start, results = threading.Barrier(2), []

        def rebuild() -> None:
            """Rebuild once both threads are ready."""
            start.wait(5)
            results.append(self.requests.build_all(self.doc))

        workers = [threading.Thread(target=rebuild) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(30)
        self.assertEqual(sorted(type(r).__name__ for r in results), ["BuildBusy", "BuildOk"])
        self.assertEqual((self.figs / "runs.txt").read_text(encoding="utf-8"), "run\n")


class WhenItRuns(CommandTree):
    """Startup always runs the command without --no-build; with it, only when nothing is imported yet or the pages on
    screen do not stand for the commit checked out (run.command_due_at_startup, ADR-0059 D9); the watch never runs it;
    a figure document without a command imports as it always did."""

    def runs(self) -> str:
        """What the stand-in command logged, one "run" line per run ("" when it never ran)."""
        log = self.figs / "runs.txt"
        return log.read_text(encoding="utf-8") if log.exists() else ""

    def ran_for(self) -> str | None:
        """The short commit the command last ran for, or None before any run finished."""
        record = figure.command_record(self.doc)
        return record and record[0]

    def test_an_undecodable_command_record_counts_as_absent(self):
        """An unreadable marker gives no evidence that the command finished."""
        self.assertIsNone(figure.command_record(self.doc))
        (self.doc.dir / figure.COMMAND_HEAD_FILE).write_bytes(b"\xff")
        self.assertIsNone(figure.command_record(self.doc))

    def test_without_no_build_startup_always_runs_the_command(self):
        """Pages that stand for the checkout do not stop it: the command runs (here an unchanged rebuild)."""
        self.first_build()
        self.command("echo run >> runs.txt\n" + COPY_STAGED)
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=False, wait=True), BuildUnchanged)
        self.assertEqual(self.runs(), "run\n")

    def test_an_unchanged_command_keeps_a_verified_legacy_publication(self):
        """A matching legacy import keeps its name and fingerprint when a command reproduces both files."""
        first = self.first_build()
        path = self.doc.dir / build_history_store.HISTORY_FILE
        history = json.loads(path.read_bytes())
        legacy = figure.figure_src_hash(MINI_PDF, self.doc.main.read_bytes())
        history["builds"][0]["src_hash"] = legacy
        path.write_text(json.dumps(history), encoding="utf-8")
        kept = self.requests.init_doc(self.doc, no_build=False, wait=True)
        self.assertIsInstance(kept, BuildUnchanged)
        self.assertEqual((kept.build, kept.src_hash), (first.build, legacy))

    def test_no_build_runs_the_command_while_nothing_is_imported(self):
        """A pair on disk but no page images yet: --no-build still runs the command and imports what it leaves."""
        self.stage(MINI_PDF)
        self.command("echo run >> runs.txt\n" + COPY_STAGED)
        self.place(OTHER_PDF)
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildOk)
        self.assertEqual((self.runs(), self.on_screen()), ("run\n", MINI_PDF))

    def test_no_build_skips_the_command_when_the_pages_stand_for_the_checked_out_commit(self):
        """After a build head.txt names the commit checked out ('-' here, outside git): --no-build skips the command
        and nothing is imported anew."""
        self.first_build()
        self.command("echo run >> runs.txt\n" + COPY_STAGED)
        self.assertEqual(document_store.read_head(self.doc), "-")
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildSkipped)
        self.assertEqual(self.runs(), "")

    def test_no_build_runs_the_command_when_it_last_ran_for_another_commit(self):
        """The command last ran for another commit than the one checked out (a pull happened while the server was
        down): it runs, as a LaTeX document is rebuilt when its PDF lags the checkout, and records the commit it ran
        for."""
        self.first_build()
        (self.doc.dir / figure.COMMAND_HEAD_FILE).write_text("abc1234", encoding="utf-8")
        self.command("echo run >> runs.txt\n" + COPY_STAGED)
        self.requests.init_doc(self.doc, no_build=True, wait=True)
        self.assertEqual((self.runs(), self.ran_for()), ("run\n", "-"))

    def test_no_build_runs_the_command_after_a_failed_build_or_with_no_recorded_run(self):
        """A restart after a failed build runs the command again (a retry once per start, not every round); so does
        one with no recorded run (an instance from before the record)."""
        self.first_build()
        self.command("exit 9\n")
        self.assertIsInstance(self.requests.build_all(self.doc), BuildFailed)
        self.command("echo run >> runs.txt\n" + COPY_STAGED)
        self.requests.init_doc(self.doc, no_build=True, wait=True)
        self.assertEqual(self.runs(), "run\n")
        (self.doc.dir / figure.COMMAND_HEAD_FILE).unlink()
        self.requests.init_doc(self.doc, no_build=True, wait=True)
        self.assertEqual(self.runs(), "run\nrun\n")

    def test_a_run_records_its_commit_whatever_comes_of_it_and_is_then_not_due(self):
        """Before its first run the command is due; a run that fails still records the commit checked out ('-' here,
        outside git), so the command is not due again until HEAD moves; another recorded commit makes it due. A
        figure document without a command is never due."""
        self.assertTrue(self.requests.command_due(self.doc))
        self.command("exit 9\n")
        self.assertIsInstance(self.requests.build_all(self.doc), BuildFailed)
        self.assertEqual(self.ran_for(), "-")
        self.assertFalse(self.requests.command_due(self.doc))
        (self.doc.dir / figure.COMMAND_HEAD_FILE).write_text("abc1234", encoding="utf-8")
        self.assertTrue(self.requests.command_due(self.doc))
        self.doc.build_command = None
        self.assertFalse(self.requests.command_due(self.doc))

    def test_a_run_records_its_commit_only_once_it_is_over(self):
        """While the command runs, the commit it runs for is not recorded yet and a mark says a run is unfinished: the
        command is still due (a restart cutting the run short leaves it due, ADR-0059 D4) and the build lock turns a
        second start away. Once the run is over - here it fails - the commit and the command path are recorded, the
        mark is gone and the command is no longer due."""
        self.first_build()
        (self.doc.dir / figure.COMMAND_HEAD_FILE).write_text("abc1234", encoding="utf-8")
        self.command("touch started\nwhile [ ! -e go ]; do sleep 0.02; done\nexit 9\n")
        self.assertIsInstance(self.requests.build_async(self.doc), BuildStarted)
        self.addCleanup((self.figs / "go").touch)
        self.wait_for(self.figs / "started")
        self.assertEqual(self.ran_for(), "abc1234")
        self.assertTrue(figure.command_run_unfinished(self.doc))
        self.assertTrue(self.requests.command_due(self.doc))
        self.assertIsInstance(self.requests.build_async(self.doc), BuildBusy)
        (self.figs / "go").touch()
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        self.assertEqual(document_store.state_snapshot(self.doc)["state"], "fail")
        self.assertEqual(figure.command_record(self.doc), ("-", "figs/build.sh"))
        self.assertFalse(figure.command_run_unfinished(self.doc))
        self.assertFalse(self.requests.command_due(self.doc))

    def test_a_new_command_path_is_due_and_a_record_without_a_path_is_due_once(self):
        """The command last ran for the commit checked out: another configured path (limn doc build ... --restart) makes
        it due, so a --no-build restart runs the new command; a record written before the path was kept is due once."""
        self.first_build()
        other = self.figs / "other.sh"
        other.write_text("#!/bin/sh\necho other >> runs.txt\n" + COPY_STAGED, encoding="utf-8")
        other.chmod(0o755)
        self.assertFalse(self.requests.command_due(self.doc))
        self.doc.build_command = Path("figs/other.sh")
        self.assertTrue(self.requests.command_due(self.doc))
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildUnchanged)
        self.assertEqual((self.runs(), figure.command_record(self.doc)), ("other\n", ("-", "figs/other.sh")))
        self.assertFalse(self.requests.command_due(self.doc))
        (self.doc.dir / figure.COMMAND_HEAD_FILE).write_text("-", encoding="utf-8")
        self.assertTrue(self.requests.command_due(self.doc))
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildUnchanged)
        self.assertEqual(self.runs(), "other\nother\n")
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildSkipped)

    def test_a_run_a_pull_overtook_publishes_nothing_and_stays_due(self):
        """A LaTeX rebuild's pull moves HEAD while the command runs - here the command itself commits in the
        manuscript's real repository, then writes its pair and exits 0: the run's output - the pair already on screen
        after a build that succeeded, or a new render - is not published (BuildFailed figure_build, superseded), what it
        left is rejected, the screen and head.txt stay, and the command is due for the commit checked out now. A run
        the checkout stays still for is published as its commit."""
        started = self.git_repository()
        self.stage(MINI_PDF)
        self.command(COPY_STAGED)
        self.assertIsInstance(self.requests.build_all(self.doc), BuildOk)
        self.assertEqual(document_store.read_head(self.doc), started)
        self.command(MOVE_HEAD + COPY_STAGED)
        for staged in (MINI_PDF, OTHER_PDF):  # the pair on screen first: only the check at exit sees that one
            with self.subTest(staged=staged[-40:]):
                self.stage(staged)
                before = self.head()
                res = self.requests.build_all(self.doc)
                self.assertNotEqual(self.head(), before)
                self.assertIsInstance(res, BuildFailed)
                assert isinstance(res, BuildFailed)
                self.assertEqual(res.kind, "figure_build")
                self.assertTrue(res.detail.startswith("superseded: "), res.detail)
                self.assertEqual((self.on_screen(), document_store.read_head(self.doc)), (MINI_PDF, started))
                self.assertTrue(self.requests.command_due(self.doc))
                self.assertFalse(self.requests.refresh_watched(self.doc))
        self.command(COPY_STAGED)
        self.stage(OTHER_PDF)
        res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildOk)
        self.assertEqual((self.on_screen(), document_store.read_head(self.doc)), (OTHER_PDF, self.head()))
        self.assertFalse(self.requests.command_due(self.doc))

    def test_an_import_whose_checkout_left_the_runs_commit_publishes_nothing(self):
        """The checkout moves after the command exited, before the import has read the lines of the scripts the map
        names: render_figure_doc, given the commit the run started from (head), looks at the checkout once those lines
        are read and renders nothing - the pair is rejected, the screen and head.txt stay - so a pin's lines never come
        from another commit than the pages. The repository is real and its HEAD really moves; head is the argument
        command_build hands the import."""
        started = self.git_repository()
        self.first_build()
        self.place(OTHER_PDF)
        ready = figure.read_figure_import(self.doc, self.requests.figure_looks)
        assert isinstance(ready, figure.FigureImport), ready
        self.git("commit", "--allow-empty", "-q", "-m", "pulled")
        res = figure.render_figure_doc(self.doc, self.requests.config(), ready, started)
        self.assertIsInstance(res, BuildFailed)
        assert isinstance(res, BuildFailed)
        self.assertEqual(res.kind, "figure_build")
        self.assertTrue(res.detail.startswith("superseded: the checkout moved from %s to %s" % (started, self.head())))
        self.assertEqual((self.on_screen(), document_store.read_head(self.doc)), (MINI_PDF, started))
        self.assertTrue(figure.settled_rejected(self.doc))
        self.assertTrue(self.requests.command_due(self.doc))
        self.assertFalse(self.requests.refresh_watched(self.doc))

    def test_the_watch_imports_new_files_without_running_the_command(self):
        """A tick that finds a new agreeing pair imports it as for any figure document; the command does not run."""
        self.first_build()
        self.command("echo run >> runs.txt\nexit 9\n")
        self.place(OTHER_PDF)
        self.assertTrue(self.requests.refresh_watched(self.doc))
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        self.assertEqual(self.on_screen(), OTHER_PDF)
        self.assertFalse((self.figs / "runs.txt").exists())

    def test_a_figure_document_without_a_command_is_imported_as_before(self):
        """No command: a rebuild request is refused (view_only_no_rebuild) and startup imports the pair on disk."""
        plain = Doc(
            "plain", "그림", "figure", self.figs, self.figs / "out" / "figures.limnmap.json", paths=self.doc.paths
        )
        plain.dir.mkdir(parents=True)
        self.assertEqual((plain.runs_build_command, plain.rebuildable), (False, False))
        self.stage(MINI_PDF)
        self.command("echo run >> runs.txt\n" + COPY_STAGED)
        self.place(MINI_PDF)
        self.assertIsInstance(self.requests.init_doc(plain, no_build=False, wait=True), BuildOk)
        self.assertFalse((self.figs / "runs.txt").exists())


class FailedRunLeftovers(CommandTree):
    """What a failed or timed-out command left on disk is rejected (ADR-0059 D6): the watch never imports it and never
    turns the failed build state ok for it, not even a pair it read before or while the command ran; once a file
    changes again (an export by hand) the watch imports as usual."""

    THIRD_PDF = MINI_PDF.replace(b"Reviewer one", b"Reviewer six")

    def assert_still_failed(self) -> None:
        """The screen holds the first render and the build state is the failure."""
        self.assertEqual(self.on_screen(), MINI_PDF)
        self.assertEqual(document_store.state_snapshot(self.doc)["state"], "fail")

    def test_a_pair_written_before_a_later_step_failed_is_never_imported_by_the_watch(self):
        """The command writes a map and a PDF that agree and then exits 3: the watch does nothing while it runs (the
        lock is held) nor in the ticks after; a later export by hand is imported."""
        self.first_build()
        self.stage(OTHER_PDF)
        self.command(COPY_STAGED + "touch written\nwhile [ ! -e go ]; do sleep 0.02; done\nexit 3\n")
        self.addCleanup((self.figs / "go").touch)
        self.assertIsInstance(self.requests.build_async(self.doc), BuildStarted)
        self.wait_for(self.figs / "written")
        self.assertFalse(self.requests.refresh_watched(self.doc))
        self.assertTrue(self.doc.lock.locked(), "the command was over before the watch looked")
        (self.figs / "go").touch()
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        for _ in range(2):
            self.assertFalse(self.requests.refresh_watched(self.doc))
        self.assert_still_failed()
        self.place(OTHER_PDF)
        self.assertTrue(self.requests.refresh_watched(self.doc))
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        self.assertEqual((self.on_screen(), document_store.state_snapshot(self.doc)["state"]), (OTHER_PDF, "ok"))

    def test_a_pair_left_by_a_command_that_ran_out_of_time_is_never_imported(self):
        """The same for a command that wrote the pair and was killed at the timeout."""
        self.first_build()
        self.settings.timeout = HANG_TIMEOUT
        self.stage(OTHER_PDF)
        self.command(COPY_STAGED + "sleep 30\n")
        failed = self.requests.build_all(self.doc)
        self.assertIsInstance(failed, BuildFailed)
        self.assertEqual(failed.kind, "timeout")
        self.assertFalse(self.requests.refresh_watched(self.doc))
        self.assert_still_failed()

    def test_a_pair_the_watch_read_before_a_failed_run_is_not_imported_after_it(self):
        """The watch read a pair that agrees, then a command took the lock and failed - leaving that pair, or writing
        another: the import the watch then starts imports nothing (BuildBusy) and the failure stands."""
        for leaves in ("exit 3\n", COPY_STAGED + "exit 3\n"):
            with self.subTest(leaves=leaves):
                self.first_build()
                self.place(OTHER_PDF)
                ready = figure.pending_import(self.doc, self.requests.figure_looks, 72, first=False)
                self.assertIsNotNone(ready)
                assert ready is not None
                self.stage(self.THIRD_PDF)
                self.command(leaves)
                self.assertIsInstance(self.requests.build_all(self.doc), BuildFailed)
                self.assertIsInstance(self.requests.import_figure(self.doc, ready, wait=True), BuildBusy)
                self.assert_still_failed()
                self.assertFalse(self.requests.refresh_watched(self.doc))
                self.assert_still_failed()

    def cut_short(self) -> BuildRequests:
        """A rebuild at a commit that already had a successful run, cut short by the server stopping right after the
        command wrote a pair that agrees (OTHER_PDF): the mark that it was running is left behind and the record still
        names the commit and the command. Answers the build service of the restarted server."""
        self.first_build()
        self.assertFalse(self.requests.command_due(self.doc))
        figure.start_command_run(self.doc, "-")
        self.place(OTHER_PDF)
        return BuildRequests(lambda: self.settings, lambda: {}, lambda: [self.doc], lambda: "T", build_failure_log)

    def test_a_run_cut_short_runs_again_at_a_no_build_restart_and_its_pair_is_never_imported(self):
        """The mark makes the command due, so a --no-build restart runs it again and imports what the rerun leaves -
        never the pair the cut-short run wrote; the mark is then gone and the command no longer due."""
        restarted = self.cut_short()
        self.stage(self.THIRD_PDF)
        self.command("echo run >> runs.txt\n" + COPY_STAGED)
        self.assertTrue(restarted.command_due(self.doc))
        self.assertIsInstance(restarted.init_doc(self.doc, no_build=True, wait=True), BuildOk)
        self.assertEqual((self.figs / "runs.txt").read_text(encoding="utf-8"), "run\n")
        self.assertEqual(self.on_screen(), self.THIRD_PDF)
        self.assertFalse(figure.command_run_unfinished(self.doc))
        self.assertFalse(restarted.command_due(self.doc))

    def test_what_a_run_cut_short_left_is_rejected_at_startup_even_when_the_rerun_cannot_start(self):
        """Startup rejects the cut-short run's pair like a failed run's before anything imports, so even when the rerun
        never starts (the command is no longer executable) neither startup nor the watch imports that pair."""
        restarted = self.cut_short()
        self.script.chmod(0o644)
        failed = restarted.init_doc(self.doc, no_build=True, wait=True)
        self.assertIsInstance(failed, BuildFailed)
        assert isinstance(failed, BuildFailed)
        self.assertEqual(failed.kind, "figure_build")
        for _ in range(2):
            self.assertFalse(restarted.refresh_watched(self.doc))
        self.assert_still_failed()

    def test_a_run_cut_short_and_then_cleared_leaves_its_pair_rejected_and_no_mark(self):
        """The owner clears the command (limn doc build ... --clear --restart) after a run was cut short: startup still
        finds the mark, rejects the pair the run wrote and, since nothing will run the command again, drops the mark;
        the pair is never imported, and a later export by hand is."""
        restarted = self.cut_short()
        self.doc.build_command = None
        self.assertIsInstance(restarted.init_doc(self.doc, no_build=True, wait=True), BuildSkipped)
        self.assertFalse(figure.command_run_unfinished(self.doc))
        for _ in range(2):
            self.assertFalse(restarted.refresh_watched(self.doc))
        self.assertEqual(self.on_screen(), MINI_PDF)
        self.place(self.THIRD_PDF)
        self.assertTrue(restarted.refresh_watched(self.doc))
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        self.assertEqual(self.on_screen(), self.THIRD_PDF)

    def test_a_build_that_starts_after_the_watchs_lock_check_and_fails_keeps_its_rejection(self):
        """The interleaving review found: the watch passes its lock check, then a build starts and its command writes a
        new PDF; the watch would read it with the old map (they do not agree), the command then writes the map and
        fails, rejecting the pair it left - and a deferral the watch settled after that would undo the rejection, so
        the next tick imported the failed render. The watch reads and settles only under the build lock, so here it
        reads nothing; the rejection stands and no later tick imports the pair."""
        self.first_build()
        self.stage(OTHER_PDF)
        self.command(
            "cp src/next.pdf out/figures.pdf\ntouch pdf-written\nwhile [ ! -e go ]; do sleep 0.02; done\n"
            "cp src/next.limnmap.json out/figures.limnmap.json\nexit 3\n"
        )
        self.addCleanup((self.figs / "go").touch)
        changed, read = figure.files_changed, figure.read_figure_import
        started: list[object] = []

        def build_starts_then_check(D, looks, dpi, *, first):
            """Right after the watch's lock check: the build starts and its command writes the new PDF; then the
            check."""
            if not started:
                started.append(self.requests.build_async(self.doc))
                self.wait_for(self.figs / "pdf-written")
            return changed(D, looks, dpi, first=first)

        def read_then_let_the_command_fail(D, looks=None):
            """The watch's read (the new PDF with the old map), then the command writes the map and fails before the
            watch settles what it read."""
            found = read(D, looks)
            (self.figs / "go").touch()
            self.assertTrue(self.doc.lock.acquire(timeout=10))
            self.doc.lock.release()
            return found

        with (
            mock.patch.object(figure, "files_changed", side_effect=build_starts_then_check),
            mock.patch.object(figure, "read_figure_import", side_effect=read_then_let_the_command_fail),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertFalse(self.requests.refresh_watched(self.doc))
        self.assertIsInstance(started[0], BuildStarted)
        (self.figs / "go").touch()
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        for _ in range(2):
            self.assertFalse(self.requests.refresh_watched(self.doc))
        self.assert_still_failed()

    def test_a_build_asked_for_while_the_watch_reads_is_turned_away(self):
        """The other order: a build is asked for while the watch reads the files (a new PDF with the old map). It is
        turned away (BuildBusy), as by any build in progress, so it cannot fail and reject in the middle of the read;
        run after it, it fails and rejects what it left, and the deferral the watch settled before does not undo that."""
        self.first_build()
        self.stage(OTHER_PDF)
        self.command(COPY_STAGED + "exit 3\n")
        pdf = self.figs / "out" / "figures.pdf"
        pdf.write_bytes(OTHER_PDF)
        later = time.time() + 5
        os.utime(pdf, (later, later))
        read = figure.read_figure_import
        during: list[object] = []

        def read_then_build(D, looks=None):
            """The watch's read, then - once - a build of the document asked for before the watch settles."""
            found = read(D, looks)
            if not during:
                during.append(self.requests.build_all(self.doc))
            return found

        with (
            mock.patch.object(figure, "read_figure_import", side_effect=read_then_build),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertFalse(self.requests.refresh_watched(self.doc))
        for _ in range(2):
            self.assertFalse(self.requests.refresh_watched(self.doc))
        self.assertIsInstance(during[0], BuildBusy)
        self.assertIsInstance(self.requests.build_all(self.doc), BuildFailed)
        for _ in range(2):
            self.assertFalse(self.requests.refresh_watched(self.doc))
        self.assert_still_failed()


class FreshClone(CommandTree):
    """A serving clone of a repository that commits no renders (ADR-0059 D8): when the run starts, figs/out - the map
    and the PDF - does not exist yet; the command makes it."""

    def setUp(self):
        """No figs/out; the stand-in command renders MINI_PDF into a new figs/out."""
        super().setUp()
        (self.figs / "out").rmdir()
        self.stage(MINI_PDF)
        self.command(RENDER_FRESH)

    def test_the_startup_build_runs_the_command_and_imports_its_render(self):
        """init_doc without --no-build runs the command first and imports the pair it wrote."""
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=False, wait=True), BuildOk)
        self.assertEqual(self.on_screen(), MINI_PDF)

    def test_with_no_build_the_startup_build_runs_the_command_too(self):
        """--no-build (limn add's default): nothing is imported yet, so the command runs all the same."""
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildOk)
        self.assertEqual(self.on_screen(), MINI_PDF)

    def test_a_failed_first_build_leaves_the_document_empty_and_the_watch_quiet(self):
        """The command fails: nothing is imported (no page images), the watch finds nothing to import, and the next
        rebuild request that succeeds imports the render."""
        self.command("exit 3\n")
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildFailed)
        self.assertEqual(page_folder_store.page_list(document_store.cur_pages(self.doc), 72), [])
        self.assertFalse(self.requests.refresh_watched(self.doc))
        self.command(RENDER_FRESH)
        self.assertIsInstance(self.requests.build_all(self.doc), BuildOk)
        self.assertEqual(self.on_screen(), MINI_PDF)

    def test_a_pair_a_failed_first_run_wrote_is_never_imported_into_the_empty_document(self):
        """The first run writes a pair that agrees and then fails: the document has no page images, yet the rejection
        wins over that - neither the watch nor a later startup imports the pair, not even once the command is cleared
        (limn doc build ... --clear) and the startup import rules apply; a file that changes again is imported."""
        self.command(RENDER_FRESH + "exit 3\n")
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildFailed)
        self.assertTrue(figure.settled_rejected(self.doc))
        self.assertFalse(self.requests.refresh_watched(self.doc))
        self.doc.build_command = None
        self.assertFalse(figure.files_changed(self.doc, self.requests.figure_looks, 72, first=True))
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildSkipped)
        self.assertEqual(page_folder_store.page_list(document_store.cur_pages(self.doc), 72), [])
        self.assertFalse(self.requests.refresh_watched(self.doc))
        self.place(OTHER_PDF)
        self.assertTrue(self.requests.refresh_watched(self.doc))
        self.assertTrue(self.doc.lock.acquire(timeout=10))
        self.doc.lock.release()
        self.assertEqual(self.on_screen(), OTHER_PDF)


class FreshCloneThroughTheServer(Base):
    """The same fresh clone through server.py: --doc-build lets the figure document be picked without its map, startup
    prints a note under its line, and the document answers the API before anything was imported."""

    SPECS = ["fig=그림:figs::out/figures.limnmap.json"]

    def setUp(self):
        """figs/ with the staged render and the command figs/build.sh, no figs/out, and the fake pdftoppm on PATH."""
        super().setUp()
        self.figs = self.src / "figs"
        (self.figs / "src").mkdir(parents=True)
        (self.figs / "src" / "next.pdf").write_bytes(MINI_PDF)
        (self.figs / "src" / "next.limnmap.json").write_bytes(map_bytes(figure_map(MINI_PDF)))
        script = self.figs / "build.sh"
        script.write_text("#!/bin/sh\necho rendered\n" + RENDER_FRESH, encoding="utf-8")
        script.chmod(0o755)
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        fake_poppler(self, Path(self.bin.name))

    def tearDown(self):
        """Back to the single document before the fixture removes the manuscript."""
        ps.APP.set_docs(None)
        super().tearDown()

    def docs(self) -> list:
        """The run's documents as the composition root makes them, fig carrying its build command."""
        picked = startup_documents.pick_documents(self.src, self.SPECS, None, ["fig=figs/build.sh"])
        assert isinstance(picked, startup_documents.RunDocuments), picked
        docs = startup_documents.make_docs(self.SPECS, self.src, ps.APP.C.paths, {"fig": Path("figs/build.sh")})
        assert isinstance(docs, list), docs
        return docs

    def prepare(self, no_build: bool) -> tuple:
        """prepare() of a fresh assembly over this run's documents: (the figure document, what it printed)."""
        fresh = ApplicationFixture(ps.APP.C, ps.new_runtime(ps.APP.RT.viewer))
        self.addCleanup(fresh.RT.stop, 5)
        docs = self.docs()
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertIsNone(fresh.prepare(docs, no_build))
        return docs[0], printed.getvalue()

    def wait_built(self, fig) -> None:
        """Wait (at most 10 s) for the startup build of fig to end."""
        self.assertTrue(fig.lock.acquire(timeout=10))
        fig.lock.release()

    def starts_and_builds(self, no_build: bool) -> None:
        """prepare() starts the startup build, prints the note that the command runs first, and once the build ends the
        render is on screen."""
        fig, printed = self.prepare(no_build)
        self.assertIn("doc    fig        figure    figs/out/figures.limnmap.json  (build started)", printed)
        self.assertIn(
            "note   fig        no figure map yet (figs/out/figures.limnmap.json) - the startup build", printed
        )
        self.wait_built(fig)
        self.assertEqual((document_store.cur_pages(fig) / "figures.pdf").read_bytes(), MINI_PDF)

    def test_startup_builds_the_fresh_clone_and_notes_it(self):
        """Without --no-build the startup build runs the command first."""
        self.starts_and_builds(no_build=False)

    def test_with_no_build_startup_builds_the_fresh_clone_too(self):
        """--no-build (limn add's default) changes nothing here: nothing is imported yet, so the command runs."""
        self.starts_and_builds(no_build=True)

    def test_an_empty_document_answers_the_api_and_a_rebuild_fills_it(self):
        """The first command fails: the document has no pages yet but GET /api/docs lists it (meta, build state and
        pins.md answer too), and POST /api/rebuild?doc=fig, once the command works, imports its render."""
        script = self.figs / "build.sh"
        script.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
        fig, _ = self.prepare(no_build=True)
        self.wait_built(fig)
        # The startup watch is still running. The HTTP rebuild must share its document and build lock.
        ps.APP.set_docs([fig])
        code, _, body = split_resp(self.talk(req("GET", "/api/docs")))
        self.assertEqual(code, 200, body)
        self.assertEqual([(d["key"], d["n_pages"]) for d in json.loads(body)["docs"]], [("fig", 0)])
        for path in ("/api/meta?doc=fig", "/api/build?doc=fig", "/pins.md"):
            with self.subTest(path=path):
                code, _, body = split_resp(self.talk(req("GET", path)))
                self.assertEqual(code, 200, body)
        script.write_text("#!/bin/sh\n" + RENDER_FRESH, encoding="utf-8")
        code, _, body = split_resp(self.talk(req("POST", "/api/rebuild?doc=fig")))
        self.assertEqual((code, json.loads(body)["state"]), (200, "ok"), body)
        served = ps.APP.request_doc("fig")
        self.assertEqual((document_store.cur_pages(served) / "figures.pdf").read_bytes(), MINI_PDF)


class RebuildThroughTheServer(Base):
    """POST /api/rebuild?doc= through server.py's routes: a figure document with a build command is rebuilt (the
    command runs and its render is imported); one without a command keeps 400 view_only_no_rebuild."""

    def setUp(self):
        """Documents ms, fig (with build command figs/build.sh) and plain (the same folder, no command) under the
        fixture manuscript, an earlier render on disk (a figure document's map must exist at startup), the stand-in
        command staged with a new one, and the fake pdftoppm on PATH."""
        super().setUp()
        self.figs = self.src / "figs"
        for sub in ("out", "src"):
            (self.figs / sub).mkdir(parents=True)
        (self.figs / "out" / "figures.pdf").write_bytes(OTHER_PDF)
        (self.figs / "out" / "figures.limnmap.json").write_bytes(map_bytes(figure_map(OTHER_PDF)))
        (self.figs / "src" / "next.pdf").write_bytes(MINI_PDF)
        (self.figs / "src" / "next.limnmap.json").write_bytes(map_bytes(figure_map(MINI_PDF)))
        script = self.figs / "build.sh"
        script.write_text("#!/bin/sh\necho rendered\n" + COPY_STAGED, encoding="utf-8")
        script.chmod(0o755)
        specs = [
            "ms=본문:main.tex",
            "fig=그림:figs::out/figures.limnmap.json",
            "plain=그림:figs::out/figures.limnmap.json",
        ]
        docs = startup_documents.make_docs(specs, self.src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        docs[1].build_command = Path("figs/build.sh")
        ps.APP.set_docs(docs)
        self.fig = docs[1]
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        fake_poppler(self, Path(self.bin.name))

    def tearDown(self):
        """Back to the single document before the fixture removes the manuscript."""
        ps.APP.set_docs(None)
        super().tearDown()

    def test_a_figure_document_with_a_command_is_rebuilt_on_request(self):
        """POST /api/rebuild?doc=fig answers 200 ok, the command's render is on screen, and GET /api/build?log=1 carries
        the command's output; ?async=1 answers 202 and the build finishes in the background."""
        code, _, body = split_resp(self.talk(req("POST", "/api/rebuild?doc=fig")))
        self.assertEqual((code, json.loads(body)["state"]), (200, "ok"), body)
        self.assertEqual((document_store.cur_pages(self.fig) / "figures.pdf").read_bytes(), MINI_PDF)
        code, _, body = split_resp(self.talk(req("GET", "/api/build?doc=fig&log=1")))
        self.assertIn("rendered", json.loads(body)["log_tail"])
        code, _, body = split_resp(self.talk(req("POST", "/api/rebuild?doc=fig&async=1&force=1")))
        self.assertEqual(code, 202, body)
        self.assertTrue(self.fig.lock.acquire(timeout=10))
        self.fig.lock.release()
        self.assertEqual(document_store.state_snapshot(self.fig)["seq"], 2)

    def test_a_figure_document_without_a_command_is_still_refused(self):
        """POST /api/rebuild?doc=plain is 400 view_only_no_rebuild, as before."""
        code, _, body = split_resp(self.talk(req("POST", "/api/rebuild?doc=plain")))
        self.assertEqual((code, json.loads(body)["reason"]), (400, "view_only_no_rebuild"))
