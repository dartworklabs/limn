"""A failing input is built once (docs/handbook/build-sync.md §실패한 입력, docs/adr/0094-a-failing-input-is-built-once.md).

The rules are tested as values. The rounds run the real watch, the real pull of a local repository and the real
compile step; only the compiler process is a stand-in, which counts how often it is started.
"""

import shutil
import threading
import unittest
from pathlib import Path
from unittest import mock

import pytest

from limn.builds import document_store, latex_build, mapped_build, office_container_service as office
from limn.builds.retry_rules import FIRST_PAUSE_S, LONGEST_PAUSE_S, MACHINE_FAILED, Passing, Settled, judge, pause_over
from limn.builds.values import BuildAborted, BuildFailed, CopyFailed
from limn.platform import git as gitrun

from helpers import Base, ps, set_config


def failed(kind="no_pdf", output="! Undefined control sequence.", detail=""):
    """A build that ran and failed, with what the compiler printed last."""
    return BuildFailed(kind, detail, output, [], 1.0, None, None, None)


@pytest.mark.parametrize(
    "failure",
    [
        failed(),
        failed("no_synctex"),
        failed("typst", "error: unclosed delimiter", "exit 1"),
        failed("word", None, "본문에서 문단을 찾지 못한 글줄이 너무 많습니다(9줄 중 8줄)."),
        failed(output="latexmk 를 찾지 못했습니다."),
        failed(output="! TeX capacity exceeded, sorry [main memory size=5000000]."),
    ],
)
def test_a_compilers_own_answer_is_settled(failure):
    """What a compiler says of the input stays true until the input changes."""
    assert judge(failure, None, 100.0) == Settled()


@pytest.mark.parametrize(
    "failure",
    [
        failed("timeout"),
        failed("render", None, "page 3: pdftoppm timed out"),
        failed("pdf_copy", None, "[Errno 28] No space left on device"),
        CopyFailed("rsync exit 11: write failed", 1.0, None, 1.0),
        BuildAborted("crashed", "MemoryError()"),
        failed(output="!pdfTeX error: pdflatex: fflush() failed (No space left on device)"),
        failed(
            output="!pdfTeX error: pdflatex: fwrite() failed\n ==> Fatal error occurred, no output PDF file produced!"
        ),
        failed(output="Running 'pdflatex a.tex'\nKilled\nLatexmk: Errors"),
        failed(output="Cannot connect to the Docker daemon at unix:///var/run/docker.sock."),
        failed(output="Error response from daemon: No such container: limn-tex-0-build"),
        failed("hwp", "", "exit 137"),
        failed("word", "docker: Error response from daemon.", "exit 125"),
        failed("typst", "memory allocation of 4096 bytes failed", "exit -6"),
    ],
)
def test_a_failure_of_the_machine_is_passing(failure):
    """A timeout, no memory, no disk or no container engine says nothing of the input: it is tried again."""
    assert judge(failure, None, 100.0) == Passing(100.0, FIRST_PAUSE_S)


def test_each_passing_failure_of_one_input_doubles_the_pause_up_to_the_longest():
    """The pause grows from a minute to an hour and stays there; a settled failure in between starts it anew."""
    again, pauses = None, []
    for now in range(9):
        again = judge(failed("timeout"), again, float(now))
        pauses.append(again.pause)
    assert pauses == [60, 120, 240, 480, 960, 1920, 3600, 3600, 3600]
    assert pauses[-1] == LONGEST_PAUSE_S
    assert judge(failed("timeout"), Settled(), 5.0) == Passing(5.0, FIRST_PAUSE_S)


def test_a_pause_is_over_when_its_time_is_up_or_the_clock_was_set_back():
    """A failure that seems to come from the future has no known age, so its pause counts as over."""
    passing = Passing(1000.0, 60.0)
    assert [pause_over(passing, now) for now in (1000.0, 1059.9, 1060.0, 999.0)] == [False, False, True, True]


def test_the_office_tools_are_others_once_the_image_is_made():
    """A HWP document that failed for want of tools is another input when `limn para setup` has made the image."""
    away = office.NoOfficeTools("run the setup")
    here = office.InContainer(office.Docker("/usr/bin/docker"), "limn-office:1", "sha256:1")
    signed = []
    for tools in (away, away, here):
        with mock.patch.object(office, "image_tools", return_value=tools):
            signed.append(office.tools_signature("hwp"))
    assert signed[0] == signed[1] != signed[2]


class Clock:
    """A clock that stands still until it is told to go on."""

    def __init__(self):
        """Some time."""
        self.now = 1_000_000.0

    def __call__(self):
        """The time it stands at."""
        return self.now


class RoundsAfterAFailure(Base):
    """The watch's rounds over a clean main checkout whose latest commit does not compile."""

    def setUp(self):
        """Track a local bare origin, turn --git-pull on, and count the compiler's starts."""
        super().setUp()
        self.origin = Path(self.tmp.name) / "origin.git"
        for args in (
            ("init", "--quiet", "-b", "main"),
            ("config", "user.email", "alice@example.com"),
            ("config", "user.name", "Alice"),
            ("add", "main.tex"),
            ("commit", "--quiet", "-m", "Break the manuscript"),
            ("clone", "--quiet", "--bare", str(self.src), str(self.origin)),
            ("remote", "add", "origin", str(self.origin)),
            ("push", "--quiet", "-u", "origin", "main"),
        ):
            self.git(*args)
        set_config(git_pull=True)
        self.doc = ps.APP.docs[0]
        self.output, self.late, self.runs = "! Undefined control sequence.", False, 0
        self.clock = Clock()
        ps.APP.build_requests.failures.clock = self.clock
        patch = mock.patch.object(latex_build, "run_logged", side_effect=self.compile)
        patch.start()
        self.addCleanup(patch.stop)

    def git(self, *args):
        """Run git in the manuscript."""
        done = gitrun.run_git(args, self.src, 10)
        self.assertEqual(done.returncode, 0, done.stderr)

    def compile(self, cmd, cwd, timeout, env=None, **_how):
        """The compiler: it never makes a PDF."""
        self.runs += 1
        return (None if self.late else 12), self.output, self.late

    def round(self):
        """One round of the watch, with the build it may have started finished; its status."""
        out = ps.APP.sync_service.once()
        self.assertTrue(self.doc.lock.acquire(timeout=20))
        self.doc.lock.release()
        return out

    def test_a_commit_that_does_not_compile_is_built_once_and_stays_reported(self):
        """The rounds after the failed build start nothing, and the failure and its log stay for the viewer."""
        self.assertEqual(self.round()["state"], "updating")
        rounds = [self.round() for _ in range(3)]
        self.assertEqual(self.runs, 1)
        self.assertEqual({(out["state"], out["reason"]) for out in rounds}, {("error", "build_failed")})
        self.assertEqual(ps.APP.sync_service.status()["reason"], "build_failed")
        state = document_store.state_snapshot(self.doc)
        self.assertEqual(state["state"], "fail")
        self.assertIn("Undefined control sequence", state["log_tail"])

    def test_a_package_the_container_lacks_is_said_with_the_way_out_and_only_there(self):
        """With this computer's own TeX the same error means a package to install, and Limn adds nothing."""
        self.output = "! LaTeX Error: File `newtxtext.sty' not found."
        commands = Path(self.tmp.name) / "cache" / "limn" / "tex" / "run"
        commands.mkdir(parents=True)
        (commands / "latexmk").write_text("#!/bin/sh\n", encoding="utf-8")
        (commands / "latexmk").chmod(0o755)
        said = []
        for cache in ("cache", "elsewhere"):
            here = {"PATH": "%s:/usr/bin:/bin" % commands, "XDG_CACHE_HOME": str(Path(self.tmp.name) / cache)}
            with mock.patch.dict("os.environ", here):
                self.round()
            said.append(document_store.state_snapshot(self.doc)["log_tail"])
            self.git("commit", "--quiet", "--allow-empty", "-m", "Build once more")
        self.assertIn("Docker image that has no newtxtext.sty", said[0])
        self.assertIsNone(MACHINE_FAILED.search(said[0]), "the watch would build it again and again")
        self.assertNotIn("Docker", said[1])

    def test_a_new_commit_is_built(self):
        """A commit made in the checkout itself, which no pull reports, is a new input."""
        self.round()
        self.git("commit", "--quiet", "--allow-empty", "-m", "Another commit")
        self.round()
        self.round()
        self.assertEqual(self.runs, 2)

    def test_a_file_git_does_not_track_is_part_of_the_input(self):
        """The missing file a build failed on may be one git ignores: once it is there, the commit is built again."""
        self.round()
        (self.src / "data.tikz").write_text("x", encoding="utf-8")
        self.round()
        self.round()
        self.assertEqual(self.runs, 2)

    def test_another_tool_on_path_is_part_of_the_input(self):
        """The commit is built again when latexmk is not the one it failed with."""
        self.round()
        tools = Path(self.tmp.name) / "tools"
        tools.mkdir()
        (tools / "latexmk").write_text("#!/bin/sh\n", encoding="utf-8")
        (tools / "latexmk").chmod(0o755)
        with mock.patch.dict("os.environ", {"PATH": "%s:/usr/bin:/bin" % tools}):
            self.round()
            self.round()
        self.assertEqual(self.runs, 2)

    def test_a_file_outside_the_manuscript_the_failed_build_read_is_part_of_the_input(self):
        """A style of the machine that the failed run read, once mended, has the commit built again."""
        style = Path(self.tmp.name) / "shared.sty"
        style.write_text("\\broken", encoding="utf-8")
        write = self.compile

        def reading(cmd, cwd, timeout, env=None, **_how):
            """The compiler, whose recorder file names the style."""
            (Path(cwd) / "main.fls").write_text("PWD %s\nINPUT %s\n" % (cwd, style), encoding="utf-8")
            return write(cmd, cwd, timeout, env)

        with mock.patch.object(latex_build, "run_logged", side_effect=reading):
            self.round()
            self.round()
            self.assertEqual(self.runs, 1)
            style.write_text("\\relax % mended", encoding="utf-8")
            self.round()
            self.round()
        self.assertEqual(self.runs, 2)

    def test_a_person_can_always_build_again(self):
        """A requested rebuild runs whatever failed before."""
        self.round()
        ps.APP.build_requests.build_all(self.doc)
        self.assertEqual(self.runs, 2)

    def test_a_timeout_is_tried_again_with_a_growing_pause(self):
        """The same input is tried after one minute, then after two more, and not in between."""
        self.late = True
        ran = []
        self.round()
        for _ in range(7):
            self.clock.now += 30
            self.round()
            ran.append(self.runs)
        self.assertEqual(ran, [1, 2, 2, 2, 2, 3, 3])


class WatchedInput(Base):
    """A document whose files are watched without --git-pull."""

    def test_a_passing_failure_of_a_watched_document_is_tried_again(self):
        """The manuscript watch, which builds a Typst document when it changes, also tries a timed-out build again."""
        (self.src / "paper.typ").write_text("Text.", encoding="utf-8")
        doc = ps.Doc("paper", "Paper", kind="typst", src=self.src, main=self.src / "paper.typ", paths=ps.APP.C.paths)
        ps.APP.set_docs([doc])
        requests, clock, runs = ps.APP.build_requests, Clock(), []
        requests.failures.clock = clock

        def late(cmd, cwd, timeout, stdin=None):
            """The helper, which never ends in time."""
            runs.append(clock.now)
            return None, "", True

        with (
            mock.patch.object(mapped_build, "run_logged", side_effect=late),
            mock.patch.object(shutil, "which", side_effect=lambda name: "/tools/" + name),
            mock.patch.object(requests, "build_async", side_effect=requests.build_all),
        ):
            requests.build_all(doc)
            start = clock.now
            for _ in range(20):
                clock.now += 15
                requests.watch_sources_round(threading.Event())
        self.assertEqual([when - start for when in runs], [0, 60, 180])


if __name__ == "__main__":
    unittest.main()
