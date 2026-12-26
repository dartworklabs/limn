"""limn.platform.git - how every git process is started: its environment (no GIT_* of the server's, GIT_TERMINAL_PROMPT=0),
no stdin, no controlling terminal, list arguments only; and that every git call site of the package goes through it.

The call sites are driven for real against a temporary repository while a fake `git` first on PATH records what each
process was given and then runs the real git. The server's environment carries GIT_DIR, GIT_WORK_TREE and friends
pointing nowhere, so a call that leaked them would also fail its answer.

Run: uv run pytest -q src/limn/platform/tests/test_gitrun.py
"""

import ast
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from limn.administration import token_files
from limn.builds import page_publication_service
from limn.platform import git as gitrun
from limn.platform.effects import reading
from limn.platform.git import KEPT_GIT_VARS, git_command, git_env
from limn.revisions import commit_scope, git_service, source_diff, window_service
from limn.runtime import startup
from limn.runtime.documents import RunPaths
from limn.sync import run as gitsync
from limn.sync.rules import UpToDate

from helpers_process import process_gone
from helpers_time import longer_limits

SRC = Path(gitrun.__file__).resolve().parents[1]

# The server's environment in these tests: variables that would send git elsewhere, inject configuration or prompt.
LEAKY = {
    "GIT_DIR": "/nonexistent/other.git",
    "GIT_WORK_TREE": "/nonexistent",
    "GIT_INDEX_FILE": "/nonexistent/index",
    "GIT_OBJECT_DIRECTORY": "/nonexistent/objects",
    "GIT_CONFIG_PARAMETERS": "'core.hookspath=/nonexistent'",
    "GIT_ASKPASS": "/bin/false",
    "GIT_TERMINAL_PROMPT": "1",
}
KEPT = {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes", "SSH_AUTH_SOCK": "/tmp/agent.sock", "LC_MESSAGES": "C"}

FAKE_GIT = """#!{python}
import json, os, sys
st, null = os.fstat(0), os.stat(os.devnull)
record = {{
    "argv": sys.argv[1:],
    "env": dict(os.environ),
    "stdin_devnull": (st.st_dev, st.st_ino) == (null.st_dev, null.st_ino),
    "own_session": os.getsid(0) == os.getpid(),
}}
with open({log!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(record) + "\\n")
os.execv({git!r}, [{git!r}, *sys.argv[1:]])
"""


class Environment(unittest.TestCase):
    """git_env and git_command on their own."""

    def test_drops_git_variables_but_the_ssh_transport_and_turns_prompts_off(self):
        """Every GIT_* goes except KEPT_GIT_VARS, and so does ssh's prompt program; GIT_TERMINAL_PROMPT is 0 even when the
        server set it to 1; the rest of the environment and the extra variables pass as given."""
        env = git_env(
            {**LEAKY, **KEPT, "SSH_ASKPASS": "/bin/ask", "GIT_SSH": "/usr/bin/ssh", "HOME": "/home/a", "PATH": "/bin"},
            {"LC_ALL": "C"},
        )
        self.assertEqual(
            env,
            {
                **KEPT,
                "GIT_SSH": "/usr/bin/ssh",
                "HOME": "/home/a",
                "PATH": "/bin",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ASKPASS": "",
                "SSH_ASKPASS_REQUIRE": "never",
                "GIT_OPTIONAL_LOCKS": "0",
                "LC_ALL": "C",
            },
        )
        self.assertEqual(KEPT_GIT_VARS, {"GIT_SSH_COMMAND", "GIT_SSH", "GIT_SSH_VARIANT"})

    def test_reads_the_process_environment_by_default(self):
        """Without an environ argument the server's own environment is the source."""
        with mock.patch.dict(os.environ, {"GIT_DIR": "/x", "LIMN_PROBE": "1"}):
            env = git_env()
        self.assertNotIn("GIT_DIR", env)
        self.assertEqual(env["LIMN_PROBE"], "1")

    def test_read_scope_disables_transports_and_optional_writes_after_extra_environment(self):
        """Neither inherited nor caller-extra variables can enable Git writes in a GET scope."""
        unsafe = {"GIT_NO_LAZY_FETCH": "0", "GIT_ALLOW_PROTOCOL": "file", "GIT_OPTIONAL_LOCKS": "1"}
        with reading():
            env = git_env(unsafe, unsafe)
        self.assertEqual(
            {key: env[key] for key in unsafe},
            {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_OPTIONAL_LOCKS": "0"},
        )

    def test_a_command_is_a_list_never_a_string(self):
        """git_command runs git with the caller's list as it is, after the display settings it fixes, and refuses a
        string (a defect: nothing may build a command line)."""
        command = git_command(["log", "-1"])
        self.assertEqual((command[0], command[-2:]), ("git", ["log", "-1"]))
        self.assertEqual(set(command[1:-2:2]), {"-c"})
        with self.assertRaises(TypeError):
            git_command("log -1")


# Settings people keep in ~/.gitconfig that change what git prints for a commit, or stop it from printing.
DISPLAY_SETTINGS = {
    "color.ui": "always",
    "color.diff": "always",
    "core.abbrev": "4",
    "core.quotePath": "true",
    "diff.dstPrefix": "new/",
    "diff.noprefix": "true",
    "diff.orderFile": "/nonexistent/order",
    "diff.srcPrefix": "old/",
    "diff.submodule": "log",
    "diff.suppressBlankEmpty": "true",
    "i18n.commitEncoding": "EUC-KR",
    "i18n.logOutputEncoding": "EUC-KR",
    "log.diffMerges": "off",
    "log.follow": "true",
    "log.showRoot": "false",
    "log.showSignature": "true",
}


@unittest.skipUnless(shutil.which("git"), "git not available")
class PersonalDisplaySettings(unittest.TestCase):
    """What a git command prints does not follow the display settings of the account the server runs under."""

    def setUp(self):
        """A repository whose commits hold a file with a Hangul name and a blank line, a Korean subject and a submodule
        entry, the second one signed, a merge that brings the second onto the first (self.merge, on no branch), and an
        empty home folder as HOME."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, self.repo = Path(tmp.name) / "home", Path(tmp.name) / "repo"
        self.home.mkdir()
        self.repo.mkdir()
        kept = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "XDG_CONFIG_HOME"}
        patched = mock.patch.dict(os.environ, {**kept, "HOME": str(self.home)}, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        plain_git(self.repo, "init", "--quiet", "-b", "main")
        for n, text in enumerate(("one\n\nend\n", "two\n\nend\n"), 1):
            (self.repo / "본문.tex").write_text(text, encoding="utf-8")
            plain_git(self.repo, "add", "본문.tex")
            plain_git(self.repo, "update-index", "--add", "--cacheinfo", "160000,%s,part" % (str(n) * 40))
            plain_git(self.repo, "commit", "--quiet", "-m", "제목 %d" % n)
        # A signature nobody can check: git says so among the lines it prints once it is asked to show signatures.
        head = plain_git(self.repo, "cat-file", "commit", "HEAD")
        signature = "gpgsig -----BEGIN SSH SIGNATURE-----\n AAAA\n -----END SSH SIGNATURE-----\n\n"
        signed = Path(tmp.name) / "signed"
        signed.write_text(head.replace("\n\n", "\n" + signature, 1), encoding="utf-8")
        plain_git(
            self.repo, "reset", "--soft", plain_git(self.repo, "hash-object", "-t", "commit", "-w", str(signed)).strip()
        )
        merge = ["commit-tree", "-m", "병합", "-p", "HEAD~1", "-p", "HEAD", "HEAD^{tree}"]
        self.merge = plain_git(self.repo, *merge).strip()

    def printed(self) -> list[tuple[int | None, str, str]]:
        """The history of one path, the first commit, the second and the merge, as Limn asks for them."""
        path = ["--", ":(glob)본문.tex"]
        return [
            gitrun.git(["log", "--topo-order", "--format=%H %s", *path], self.repo),
            gitrun.git(["show", "--format=", "HEAD~1"], self.repo),
            gitrun.git(["show", "--format=", "HEAD"], self.repo),
            gitrun.git(["show", "--format=", "-m", "--first-parent", self.merge], self.repo),
        ]

    def test_no_personal_setting_changes_what_git_prints(self):
        """Each of DISPLAY_SETTINGS in the global configuration leaves history and patches as they are without it. The
        merge's patch is the one of the commit it brings in."""
        expected = self.printed()
        self.assertEqual(expected[3], expected[2])
        for name, value in DISPLAY_SETTINGS.items():
            with self.subTest(setting=name):
                (self.home / ".gitconfig").unlink(missing_ok=True)
                plain_git(self.repo, "config", "--global", name, value)
                self.assertEqual(self.printed(), expected)

    def test_a_patch_spells_a_name_as_the_file_is_named(self):
        """A name outside ASCII is printed as it is, not as git's octal escapes, with git's default settings too."""
        patch = self.printed()[2][1]
        self.assertIn("diff --git a/본문.tex b/본문.tex\n", patch)
        self.assertIn("+++ b/본문.tex\n", patch)


@unittest.skipUnless(shutil.which("git"), "git not available")
class NobodyIsAsked(unittest.TestCase):
    """git starts no program that asks a person or that the account keeps for its own git commands."""

    def setUp(self):
        """A repository with one commit, an empty home folder, and a script that leaves the file `ran`."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, self.repo, self.ran = (Path(tmp.name) / name for name in ("home", "repo", "ran"))
        self.home.mkdir()
        self.repo.mkdir()
        kept = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "XDG_CONFIG_HOME"}
        self.script = Path(tmp.name) / "script"
        self.script.write_text("#!/bin/sh\ntouch %s\necho secret\n" % self.ran, encoding="utf-8")
        self.script.chmod(0o755)
        asking = {"HOME": str(self.home), "SSH_ASKPASS": str(self.script), "DISPLAY": ":0"}
        patched = mock.patch.dict(os.environ, {**kept, **asking}, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        plain_git(self.repo, "init", "--quiet", "-b", "main")
        (self.repo / "a.tex").write_text("one\n", encoding="utf-8")
        plain_git(self.repo, "add", "a.tex")
        plain_git(self.repo, "commit", "--quiet", "-m", "one")

    def test_no_password_program_is_started(self):
        """Neither the account's core.askPass nor SSH_ASKPASS opens a window when a remote wants a password: asking for
        one fails at once. ssh is told the same, which would start SSH_ASKPASS for want of a terminal."""
        helper = "!f() { echo url=https://example.com; }; f"
        for name in ("core.askPass", None):
            with self.subTest(setting=name):
                if name is not None:
                    plain_git(self.repo, "config", name, str(self.script))
                ask = ["-c", "credential.helper=", "-c", "alias.ask=%s | git credential fill" % helper, "ask"]
                rc, out, _ = gitrun.git(ask, self.repo)
                self.assertNotEqual(rc, 0)
                self.assertNotIn("secret", out)
                self.assertFalse(self.ran.exists())
        env = git_env()
        self.assertEqual((env.get("SSH_ASKPASS"), env.get("SSH_ASKPASS_REQUIRE")), (None, "never"))

    def test_a_credential_helper_is_told_not_to_ask(self):
        """git's own setting for it, which Git Credential Manager reads before it opens a browser."""
        self.assertEqual(gitrun.git(["config", "credential.interactive"], self.repo), (0, "false\n", ""))

    def test_no_hook_and_no_file_monitor_runs(self):
        """A hook of the repository, one the repository's own files bring (core.hooksPath) and the account's file
        monitor are for a person's git: a merge and a status run none of them."""
        tracked = self.repo / "hooks"
        tracked.mkdir()
        for folder in (self.repo / ".git" / "hooks", tracked):
            folder.mkdir(exist_ok=True)
            shutil.copy2(self.script, folder / "post-merge")
        plain_git(self.repo, "checkout", "--quiet", "-b", "next")
        plain_git(self.repo, "commit", "--quiet", "--allow-empty", "-m", "two")
        plain_git(self.repo, "commit", "--quiet", "--allow-empty", "-m", "three")
        plain_git(self.repo, "checkout", "--quiet", "main")
        for hooks_path, commit in ((None, "next~1"), ("hooks", "next")):
            with self.subTest(hooks_path=hooks_path):
                if hooks_path is not None:
                    plain_git(self.repo, "config", "core.hooksPath", hooks_path)
                self.assertEqual(gitrun.git(["merge", "--ff-only", commit], self.repo)[0], 0)
                self.assertFalse(self.ran.exists())
        plain_git(self.repo, "config", "core.fsmonitor", str(self.script))
        self.assertEqual(gitrun.git(["status", "--porcelain", "--untracked-files=no"], self.repo), (0, "", ""))
        self.assertFalse(self.ran.exists())

    def test_a_status_takes_no_lock_a_person_is_about_to_need(self):
        """git status refreshes the index and locks it for that, which makes a `git commit` at the same moment fail;
        the one the remote watch runs every minute leaves the index as it is."""
        index = self.repo / ".git" / "index"
        os.utime(self.repo / "a.tex", (1, 1))
        before = index.read_bytes()
        self.assertEqual(gitrun.git(["status", "--porcelain", "--untracked-files=no"], self.repo), (0, "", ""))
        self.assertEqual(index.read_bytes(), before)

    def test_where_git_tidies_the_repository_is_the_accounts_choice(self):
        """git tidies the repository after a fetch or a merge. Whether it does so in front stays as the account set it:
        behind a pull it would take files away from under the build that copies the folder next."""
        for name in ("gc.autoDetach", "maintenance.autoDetach"):
            plain_git(self.repo, "config", name, "false")
            self.assertEqual(gitrun.git(["config", "--type=bool", name], self.repo), (0, "false\n", ""))


def kill_quietly(pid: int) -> None:
    """Kill pid if it is still there (test cleanup)."""
    with contextlib.suppress(OSError):
        os.kill(pid, 9)


def comes(path: Path, within: float = 10.0) -> bool:
    """Whether path is there within so many seconds."""
    deadline = time.monotonic() + within
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    return path.exists()


def tells_pid(path: Path) -> bool:
    """Whether a process has written its number to path."""
    return path.is_file() and bool(path.read_text().strip())


class GitOutcome(unittest.TestCase):
    """The tuple adapter preserves process output and normalizes execution failures."""

    def test_success_preserves_stdout_and_stderr(self):
        """A real successful Git command retains text output including its newline."""
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(gitrun.git(["rev-parse", "--sq-quote", "a b"], directory), (0, " 'a b'\n", ""))

    def test_nonzero_preserves_stdout_and_stderr(self):
        """A real failed Git command keeps its exit code and diagnostic text."""
        with tempfile.TemporaryDirectory() as directory:
            args = ["--no-pager", "-c", "alias.fail=!printf out; printf err >&2; exit 7", "fail"]
            self.assertEqual(gitrun.git(args, directory), (7, "out", "err"))

    def test_output_that_is_not_utf8_reads_as_text_that_can_be_sent(self):
        """Bytes of another encoding in what git prints (a commit message, a name) never raise: each is U+FFFD, so the
        text can go into a JSON answer, and the output around them stays."""
        with tempfile.TemporaryDirectory() as directory:
            args = ["-c", "alias.raw=!printf 'a\\377b'; printf 'c\\377d' >&2", "raw"]
            self.assertEqual(gitrun.git(args, directory), (0, "a\ufffdb", "c\ufffdd"))

    def test_start_failure_returns_empty_execution_failure(self):
        """An absent working directory produces the same empty outcome as a missing executable."""
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(gitrun.git(["status"], Path(directory) / "missing"), (None, "", ""))

    def test_timeout_discards_partial_output(self):
        """Timed-out processes expose no partial output through the outcome adapter."""
        error = subprocess.TimeoutExpired(["git", "status"], 30, output="partial", stderr="partial error")
        with mock.patch.object(gitrun, "run_git", side_effect=error):
            self.assertEqual(gitrun.git(["status"], Path.cwd()), (None, "", ""))

    def test_a_timeout_ends_every_process_git_started(self):
        """git runs in its own group: when it runs out of time the processes it started (ssh for a fetch, a remote
        helper, here a shell alias's sleep) end with it, and run_git raises TimeoutExpired without waiting for them."""
        with tempfile.TemporaryDirectory() as directory:
            pidfile = Path(directory) / "pid"
            alias = "alias.hang=!sleep 200 & echo $! > %s; wait" % pidfile
            for limit in longer_limits(1):
                started = time.monotonic()
                with self.assertRaises(subprocess.TimeoutExpired):
                    gitrun.run_git(["--no-pager", "-c", alias, "hang"], directory, limit)
                self.assertLess(time.monotonic() - started, limit + 9)
                if tells_pid(pidfile):
                    break
            pid = int(pidfile.read_text())
            self.addCleanup(kill_quietly, pid)
            self.assertTrue(process_gone(pid), "a process git started outlived its timeout")

    def test_a_git_that_writes_gets_to_its_end_when_limn_is_killed(self):
        """A merge says how far it is. With a SIGKILL of Limn nobody reads that any more, and a git that died of it would
        leave new files under the old commit; a git that only reads has nothing to finish."""
        code = (
            "import sys; from limn.platform.git import run_git;"
            "run_git(['-c', 'alias.write=!touch began; while [ ! -e go ]; do sleep 0.02; done;"
            " echo said; echo said >&2; touch done', 'write'], sys.argv[1], 30)"
        )
        with tempfile.TemporaryDirectory() as directory:
            limn = subprocess.Popen([sys.executable, "-c", code, directory])
            self.addCleanup(limn.wait)
            self.addCleanup(limn.kill)
            self.assertTrue(comes(Path(directory) / "began"), "git did not start")
            limn.kill()
            limn.wait()
            (Path(directory) / "go").touch()
            self.assertTrue(comes(Path(directory) / "done"), "git died of what it had to say")

    def test_a_long_git_answers_its_status_and_is_waited_for_while_it_talks(self):
        """git_until gives git's exit status, and None for a git that cannot start. One that goes on saying something is
        waited for, however short a silence it may keep."""
        with tempfile.TemporaryDirectory() as tmp:
            never = threading.Event()
            self.assertEqual(gitrun.git_until(never, ["init", "--quiet", "."], tmp, 30, 30), 0)
            self.assertEqual(gitrun.git_until(never, ["rev-parse", "--verify", "--quiet", "none"], tmp, 30, 30), 1)
            self.assertIsNone(gitrun.git_until(never, ["version"], Path(tmp) / "gone", 30, 30))
            said = Path(tmp) / "said"  # a line for each second of the clock below, so it never runs on in silence
            said.touch()
            talks = 'alias.talk=!for i in 1 2 3 4 5; do echo $i >&2; echo $i >> "%s"; sleep 0.3; done' % said
            seconds = mock.Mock(monotonic=lambda: float(len(said.read_text().splitlines())))
            with mock.patch.object(gitrun, "time", seconds):
                self.assertEqual(gitrun.git_until(never, ["-c", talks, "talk"], tmp, 30, 1.5), 0)

    def test_a_long_git_told_to_stop_or_out_of_time_is_killed_with_all_it_started(self):
        """A git still at work when stop is set, when its time is up, or when it has said nothing for longer than it may
        answers None at once, and no process of it is left."""
        for ended_by in ("stop", "time", "silence"):
            with self.subTest(ended_by=ended_by), tempfile.TemporaryDirectory() as tmp:
                pid_file, stop = Path(tmp) / "pid", threading.Event()
                alias = "alias.wait=!sh -c 'echo $$ > \"%s\"; exec sleep 600'" % pid_file

                def stop_it(pid_file: Path = pid_file, stop: threading.Event = stop) -> None:
                    """Set stop once git's process has told its number."""
                    while not tells_pid(pid_file):
                        time.sleep(0.02)
                    stop.set()

                if ended_by == "stop":
                    threading.Thread(target=stop_it, daemon=True).start()
                for short in longer_limits(1):
                    limit, silence = short if ended_by == "time" else 300, short if ended_by == "silence" else 300
                    began = time.monotonic()
                    self.assertIsNone(gitrun.git_until(stop, ["-c", alias, "wait"], tmp, limit, silence))
                    self.assertLess(time.monotonic() - began, 40 if ended_by == "stop" else short + 9)
                    if tells_pid(pid_file):
                        break
                self.assertTrue(process_gone(int(pid_file.read_text())))

    def test_a_long_git_does_not_outlive_limn(self):
        """A Limn that exits while such a git is at work takes it along, though nobody set stop."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "pid"
            alias = "alias.wait=!sh -c 'echo $$ > \"%s\"; exec sleep 60'" % pid_file
            limn = (
                "import sys, threading, time\n"
                "from pathlib import Path\n"
                "from limn.platform.git import git_until\n"
                "work = (threading.Event(), ['-c', sys.argv[1], 'wait'], '.', 60, 60)\n"
                "threading.Thread(target=git_until, args=work, daemon=True).start()\n"
                "while not (Path('pid').is_file() and Path('pid').read_text().strip()):\n"
                "    time.sleep(0.02)\n"
            )
            env = dict(os.environ, PYTHONPATH=str(SRC.parent))
            subprocess.run([sys.executable, "-c", limn, alias], cwd=tmp, env=env, timeout=30, check=True)
            self.assertTrue(process_gone(int(pid_file.read_text())))

    def test_invalid_command_remains_a_programming_error(self):
        """The execution-failure outcome must not swallow command-shape defects."""
        with self.assertRaises(TypeError):
            gitrun.git("status", Path.cwd())


class NoOtherGitCall(unittest.TestCase):
    """Production modules start git only through limn.platform.git; repository setup in tests is outside this guard."""

    def test_no_module_but_gitrun_spells_a_git_command(self):
        """Production modules outside gitrun.py build git commands through git_command(...), never list literals."""
        found = []
        for path in sorted(SRC.rglob("*.py")):
            if path.relative_to(SRC).as_posix() == "platform/git.py" or "tests" in path.relative_to(SRC).parts:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                first = node.elts[0] if isinstance(node, ast.List) and node.elts else None
                if isinstance(first, ast.Constant) and first.value == "git":
                    found.append("%s:%d" % (path.relative_to(SRC), node.lineno))
        self.assertEqual(found, [])

    def test_gitrun_never_uses_a_shell(self):
        """gitrun.py starts processes only with subprocess.Popen (run_git, git_until, open_git), and passes no shell
        argument."""
        tree = ast.parse(Path(gitrun.__file__).read_text(encoding="utf-8"))
        starts = {
            "subprocess.Popen",
            "subprocess.run",
            "subprocess.call",
            "subprocess.check_call",
            "subprocess.check_output",
        }
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) in starts]
        self.assertEqual(sorted(ast.unparse(c.func) for c in calls), ["subprocess.Popen"] * 3)
        for call in calls:
            self.assertNotIn("shell", {k.arg for k in call.keywords})


def snapshot(root: Path) -> dict[str, tuple[int, int, int, bytes | None]]:
    """Bytes, size, inode and nanosecond mtime of every file and folder below root, without following links."""
    out: dict[str, tuple[int, int, int, bytes | None]] = {}
    for path in [root, *sorted(root.rglob("*"))]:
        st = path.lstat()
        data = path.read_bytes() if path.is_file() and not path.is_symlink() else None
        out[str(path.relative_to(root))] = (st.st_ino, st.st_size, st.st_mtime_ns, data)
    return out


def plain_git(cwd: Path, *args: str) -> str:
    """Set up a test repository with the real git, fixed names and dates; its stdout."""
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_AUTHOR_DATE": "2026-12-11T09:30:12+09:00",
        "GIT_COMMITTER_DATE": "2026-12-11T09:30:12+09:00",
    }
    # Setup must leave no background writer racing the first snapshot of .git/objects/maintenance.lock.
    # Scope this to the fixture commands so the reads under test still use the repository's real configuration.
    return subprocess.run(
        ["git", "-c", "maintenance.auto=false", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


@unittest.skipUnless(shutil.which("git"), "git not available")
class ReadOnlyGit(unittest.TestCase):
    """read_git: the maintenance run's history reads name the read-only environment themselves (spec open item 1)."""

    def setUp(self):
        """A repository with two commits of main.tex."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        plain_git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "main.tex").write_text("one\ntwo\n", encoding="utf-8")
        plain_git(self.repo, "add", "main.tex")
        plain_git(self.repo, "commit", "-qm", "first")
        self.first = plain_git(self.repo, "rev-parse", "HEAD").strip()
        (self.repo / "main.tex").write_text("one\ntwo changed\nthree\n", encoding="utf-8")
        plain_git(self.repo, "commit", "-qam", "second")

    def env_of(self, call) -> dict[str, str]:
        """The environment a git call gave git, as an alias that prints it shows it."""
        code, out, _err = call(["-c", "alias.showenv=!env", "showenv"], self.repo, 10)
        self.assertEqual(code, 0)
        return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)

    def test_read_git_sets_the_read_only_environment_outside_a_read_scope(self):
        """Outside any read scope read_git still blocks optional locks, lazy fetch and every transport."""
        env = self.env_of(gitrun.read_git)
        self.assertEqual(
            {key: env.get(key) for key in ("GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL", "GIT_OPTIONAL_LOCKS")},
            {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_OPTIONAL_LOCKS": "0"},
        )
        self.assertEqual(
            git_env({}, read_only=True)["GIT_OPTIONAL_LOCKS"], "0", "git_env names the environment when asked"
        )

    def test_git_outside_a_read_scope_is_unchanged(self):
        """Every other git call outside a read scope may fetch and use transports: no read restriction is added."""
        env = self.env_of(gitrun.git)
        for key in ("GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL"):
            self.assertNotIn(key, env)

    def test_read_only_git_writes_nothing(self):
        """blame, diff, rev-list and rev-parse through read_git write nothing under .git, even with a stat-dirty index
        that a plain status refreshes (the control at the end proves the index was stale)."""
        main = self.repo / "main.tex"
        main.write_bytes(main.read_bytes())
        os.utime(main, ns=(time.time_ns() + 5_000_000_000,) * 2)
        before = snapshot(self.repo / ".git")
        for args in (
            ["blame", "--porcelain", "--", "main.tex"],
            ["diff", "--no-ext-diff", "--no-renames", "-U0", self.first, "--"],
            ["rev-list", "--topo-order", "HEAD"],
            ["rev-parse", "--show-toplevel", "--absolute-git-dir", "HEAD"],
        ):
            code, _out, err = gitrun.read_git(args, self.repo, 10)
            self.assertEqual(code, 0, err)
        self.assertEqual(snapshot(self.repo / ".git"), before)
        plain_git(self.repo, "status", "--porcelain")
        self.assertNotEqual(snapshot(self.repo / ".git"), before, "the index was not stale: the test proves nothing")

    def test_read_git_in_a_partial_clone_fetches_nothing(self):
        """A blob a partial clone lacks is not fetched from its promisor remote, even when the clone's configuration
        allows the file transport: the read fails and the object store is as it was."""
        plain_git(self.repo, "config", "uploadpack.allowFilter", "true")
        clone = Path(self.tmp.name) / "clone"
        plain_git(
            Path(self.tmp.name),
            "clone",
            "-q",
            "--no-local",
            "--no-checkout",
            "--filter=blob:none",
            self.repo.as_uri(),
            str(clone),
        )
        plain_git(clone, "config", "protocol.file.allow", "always")
        before = snapshot(clone / ".git")
        code, _out, _err = gitrun.read_git(["cat-file", "-p", self.first + ":main.tex"], clone, 10)
        self.assertNotEqual(code, 0)
        code, _out, _err = gitrun.read_git(["blame", "--porcelain", self.first, "--", "main.tex"], clone, 10)
        self.assertNotEqual(code, 0)
        self.assertEqual(snapshot(clone / ".git"), before)
        code, out, _err = gitrun.git(["cat-file", "-p", self.first + ":main.tex"], clone)
        self.assertEqual((code, out), (0, "one\ntwo\n"), "a plain git fetches it: the test proves nothing otherwise")

    def test_read_git_keeps_bytes_that_are_not_utf8(self):
        """Output that is not UTF-8 never raises: such a byte comes back as a surrogate escape."""
        code, out, _err = gitrun.read_git(["-c", "alias.raw=!printf 'a\\377b'", "raw"], self.repo, 10)
        self.assertEqual((code, out), (0, "a\udcffb"))

    def test_read_git_keeps_a_cr_and_git_reads_it_as_a_line_end(self):
        """read_git gives a CR as git wrote it, so its lines are git's (LF alone); git() still reads CRLF and a lone CR
        as LF."""
        raw = ["-c", "alias.raw=!printf 'a\\rb\\r\\nc'", "raw"]
        self.assertEqual(gitrun.read_git(raw, self.repo, 10)[:2], (0, "a\rb\r\nc"))
        self.assertEqual(gitrun.git(raw, self.repo, 10)[:2], (0, "a\nb\nc"))

    def test_read_git_normalizes_start_failure_and_timeout(self):
        """A git that cannot start, or runs out of time, gives the empty outcome git() gives."""
        self.assertEqual(gitrun.read_git(["status"], self.repo / "missing", 10), (None, "", ""))
        error = subprocess.TimeoutExpired(["git", "status"], 1)
        with mock.patch.object(gitrun, "run_git", side_effect=error):
            self.assertEqual(gitrun.read_git(["status"], self.repo, 1), (None, "", ""))


@unittest.skipUnless(shutil.which("git"), "git not available")
class CallSites(unittest.TestCase):
    """Each git call site of the package, run against a real repository through a recording fake git."""

    def setUp(self):
        """A repository with two commits of main.tex tracking a local bare origin (no network); a fake git first on
        PATH; the server's environment carrying LEAKY and KEPT; and stdin replaced by a pipe, so a child that inherited
        it would not see /dev/null."""
        real_git = shutil.which("git")
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.repo, self.log, fake = root / "repo", root / "git.log", root / "bin"
        fake.mkdir()
        (fake / "git").write_text(FAKE_GIT.format(python=sys.executable, log=str(self.log), git=real_git))
        (fake / "git").chmod(0o755)
        self.repo.mkdir()
        self.origin = root / "origin.git"
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

        def git(*args):
            """The real git in the repository, set up without the fake one or the leaky environment."""
            return subprocess.run(
                [real_git, *args], cwd=self.repo, env=clean, check=True, capture_output=True, text=True
            )

        git("init", "--quiet", "-b", "main")
        git("config", "user.email", "alice@example.com")
        git("config", "user.name", "Alice")
        self.commits = []
        for text in ("one\n", "two\n"):
            (self.repo / "main.tex").write_text(text)
            git("add", "main.tex")
            git("commit", "-qm", text)
            self.commits.append(git("rev-parse", "HEAD").stdout.strip())
        git("clone", "--quiet", "--bare", str(self.repo), str(self.origin))
        git("remote", "add", "origin", str(self.origin))
        git("fetch", "--quiet", "origin")
        git("branch", "--quiet", "--set-upstream-to=origin/main")
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.addCleanup(self.tmp.cleanup)
        stack.enter_context(
            mock.patch.dict(os.environ, {**LEAKY, **KEPT, "PATH": "%s:%s" % (fake, os.environ["PATH"])})
        )
        saved = os.dup(0)
        read, write = os.pipe()
        os.dup2(read, 0)
        os.close(read)
        stack.callback(os.close, write)
        stack.callback(os.close, saved)
        stack.callback(os.dup2, saved, 0)

    def records(self):
        """Every git process the fake git saw so far, in order."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_isolated_environment_still_obeys_git_and_read_scope_restrictions(self):
        """An isolated caller may omit ambient settings, but cannot opt out of Git hygiene or read restrictions."""
        with reading():
            result = gitrun.run_git(
                ["rev-parse", "--show-toplevel"],
                self.repo,
                10,
                environ={**LEAKY, "PATH": os.environ["PATH"]},
                extra_env={"GIT_ALLOW_PROTOCOL": "https", "GIT_CONFIG_NOSYSTEM": "1"},
            )
        self.assertEqual(result.stdout.strip(), str(self.repo))
        (call,) = self.records()
        self.assertTrue(call["own_session"] and call["stdin_devnull"])
        self.assertFalse(set(KEPT).intersection(call["env"]))
        self.assertNotIn("GIT_DIR", call["env"])
        self.assertEqual(call["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(call["env"]["GIT_ALLOW_PROTOCOL"], "")
        self.assertEqual(call["env"]["GIT_CONFIG_NOSYSTEM"], "1")

    def assert_hygienic(self, what, call):
        """Run call(); it must start at least one git, and every git it starts has no value of LEAKY,
        no prompt in a terminal or a window, the KEPT ones, /dev/null as stdin and a session of its own. Returns call's result."""
        before = len(self.records())
        result = call()
        started = self.records()[before:]
        self.assertTrue(started, "%s started no git" % what)
        for rec in started:
            with self.subTest(what, argv=rec["argv"]):
                self.assertEqual((set(LEAKY) - {"GIT_TERMINAL_PROMPT", "GIT_ASKPASS"}) & set(rec["env"]), set())
                self.assertEqual(rec["env"]["GIT_ASKPASS"], "")
                self.assertEqual(rec["env"]["GIT_TERMINAL_PROMPT"], "0")
                self.assertEqual({k: rec["env"].get(k) for k in KEPT}, KEPT)
                self.assertTrue(rec["stdin_devnull"])
                self.assertTrue(rec["own_session"])
        return result

    def test_every_call_site_runs_a_clean_git(self):
        """run_git, gitrun.git and git_exec, the history and the streamed diff (through the window cache), the --git-pull
        steps, the build's head, the startup label's origin URL and the token file's repository check each start git
        cleanly - and, despite GIT_DIR pointing nowhere, read the right repository."""
        repo, (first, second) = self.repo, self.commits
        doc = SimpleNamespace(
            shows_revisions=True,
            numbers_paragraphs=False,
            main=repo / "main.tex",
            src=repo,
            registered_main=repo / "main.tex",
            registered_src=repo,
            registered_manuscript=repo,
            paths=RunPaths(repo, repo / "main.tex", repo.with_name("state")),
        )

        done = self.assert_hygienic("run_git", lambda: gitrun.run_git(["rev-parse", "--show-toplevel"], repo, 10))
        self.assertEqual(done.stdout.strip(), str(repo))
        rc, out, _ = self.assert_hygienic("gitrun.git", lambda: gitrun.git(["rev-parse", "HEAD"], repo))
        self.assertEqual((rc, out.strip()), (0, second))
        ran = self.assert_hygienic("git_exec", lambda: git_service.git_exec(["cat-file", "-t", first], repo, 10, 4096))
        self.assertEqual(ran[:2], (0, b"commit\n"))

        history = self.assert_hygienic("revision_history", lambda: window_service.revision_history(doc))
        self.assertEqual([r["id"] for r in history["revisions"]], [second, first])
        # the request context's only part a plain diff reads is the run's window cache (its HEAD check runs git too)
        context = SimpleNamespace(windows=window_service.WindowCache())
        diff = self.assert_hygienic("revision_diff", lambda: source_diff.revision_diff(doc, second, None, context))
        self.assertIn("+two", diff["diff"])
        changes = self.assert_hygienic(
            "revision_changes", lambda: commit_scope.revision_changes(repo, first, second, ["main.tex"])
        )
        self.assertEqual([c.new_path for c in changes], ["main.tex"])

        outcome = self.assert_hygienic("gitsync.pull", lambda: gitsync.pull(repo, False, gitrun.git))
        self.assertEqual(outcome, UpToDate(second))

        state = Path(self.tmp.name) / "state"
        (state / "pages-1").mkdir(parents=True)
        head = self.assert_hygienic(
            "page_publication_service.commit_pages",
            lambda: page_publication_service.commit_pages(
                SimpleNamespace(dir=state, src=repo, holds_lock=threading.Lock()), state / "pages-1"
            ),
        )
        self.assertEqual(head, second[: len(head)])
        url = self.assert_hygienic("startup.git_remote_url", lambda: startup.git_remote_url(repo))
        self.assertEqual(url, str(self.origin))
        held = self.assert_hygienic(
            "token_files.git_tree_holding", lambda: token_files.git_tree_holding(repo / "cfg" / "x.token")
        )
        self.assertEqual(held, (str(repo), None))

    def test_the_token_file_check_reads_messages_in_the_c_locale(self):
        """git_tree_holding still reads git's messages in the C locale (LC_ALL=C on top of the clean environment)."""
        self.assert_hygienic(
            "token_files.git_tree_holding", lambda: token_files.git_tree_holding(self.repo / "x.token")
        )
        self.assertEqual(self.records()[-1]["env"]["LC_ALL"], "C")


if __name__ == "__main__":
    unittest.main()
