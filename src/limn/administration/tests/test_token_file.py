"""Agent token files (docs/adr/0007-agent-token-file.md): agents on the serving machine send the token the owner saved
in ~/.config/limn/<instance>.token, so an instance can turn off the headerless loopback agent (AGENT_LOOPBACK=0).

Pinned here:
- the CLI: `limn token create <instance> --save` (0600 file, 0700 folder, token not printed), `--force`, `--print`,
  `limn token path`, `limn token revoke` removing the file that held the revoked token, and the refusals (an existing
  file, a git work tree, no instance name, a failed write that must not leave a live token behind);
- the server: the pins.md clause that names the file once it exists (never for a remote reader, never the token), the
  401 a headerless local request gets with the loopback agent off, and --agent-token-file / LIMN_AGENT_TOKEN_FILE;
- the instance manager against a real server with the loopback agent on and off: `limn status` and `limn start`
  send the token file (on curl's stdin, never its command line), explain a 401, and refuse unsafe token files.

Run: uv run pytest -q src/limn/administration/tests/test_token_file.py
"""

import errno
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from limn.administration import token_files
from limn.pins.listing import render as md_render
from limn.security import access
from limn.security.guidance import UNAUTHENTICATED, shell_path

from helpers import ps, set_config
from helpers_access import AccessBase, get, token_create, token_revoke
from helpers_crash import Disk

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"
TS_HOST = "box.tail1234.ts.net"


def run_limn(*args: str, env: dict, timeout: int = 60) -> subprocess.CompletedProcess:
    """`limn <args>` from this checkout with the given environment (a sandboxed config and data root)."""
    e = dict(env, PYTHONPATH=str(SRC))
    return subprocess.run(
        [sys.executable, "-m", "limn", *args], capture_output=True, text=True, timeout=timeout, env=e, check=False
    )


def stop_server_process(proc: subprocess.Popen, grace_seconds: float = 10) -> int:
    """Reap one probe child, escalating ignored termination to SIGKILL before its files close.

    Wait at most grace_seconds after SIGTERM and another ten seconds after SIGKILL. Return the exit status;
    propagate a final wait failure instead of reporting an unreaped process as stopped.
    """
    if proc.poll() is None:
        proc.terminate()
    try:
        return proc.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait(timeout=10)


class ChildServerCleanup(unittest.TestCase):
    """The probe owns its real child until it is reaped, even when graceful termination is ignored."""

    def test_cleanup_kills_and_reaps_a_child_that_ignores_sigterm(self):
        """Ignoring SIGTERM cannot leak a child or keep writing after its startup output is closed."""
        proc = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                "import signal, threading; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print('ready', flush=True); threading.Event().wait()",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(proc.stdout.readline(), "ready\n")
            try:
                status = stop_server_process(proc, grace_seconds=0.05)
            except subprocess.TimeoutExpired:
                self.fail("cleanup left the child alive after its termination deadline")
            self.assertEqual(status, -signal.SIGKILL)
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            proc.stdout.close()
            proc.stderr.close()


class Sandbox:
    """A throwaway config folder, data root and home for one test: instance `paper` with its state dir."""

    def __init__(self, root: Path):
        self.root = root
        self.home = root / "home"
        self.cfg = self.home / ".config" / "limn"
        self.data = root / "data"
        self.state = self.data / "paper"
        self.ms = root / "ms"
        for d in (self.cfg, self.state, self.ms):
            d.mkdir(parents=True)
        (self.cfg / "paper.env").write_text("MANUSCRIPT=%s\nSTATE_DIR=%s\n" % (self.ms, self.state), encoding="utf-8")
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            XDG_CONFIG_HOME=str(self.home / ".config"),
            LIMN_CONFIG_DIR=str(self.cfg),
            LIMN_DATA_ROOT=str(self.data),
        )
        self.env.pop("LIMN_SOURCE_DIR", None)
        self.token_file = self.cfg / "paper.token"

    def tokens(self) -> list:
        """The instance's tokens.json entries."""
        f = self.state / "tokens.json"
        return json.loads(f.read_text(encoding="utf-8"))["tokens"] if f.exists() else []


class SandboxTest(unittest.TestCase):
    """Base for the CLI tests: a fresh Sandbox per test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.box = Sandbox(Path(self.tmp.name))

    def limn(self, *args: str) -> subprocess.CompletedProcess:
        return run_limn(*args, env=self.box.env)


# ---------------------------------------------------------------- the CLI


class SaveTokenFile(SandboxTest):
    """`limn token create <instance> --save` writes the token where agents on this machine read it."""

    def test_save_writes_a_0600_file_in_a_new_0700_folder_and_prints_no_token(self):
        """The folder is created 0700, the file 0600 with one token line; stdout stays empty (no token on screen)."""
        shutil.rmtree(self.box.cfg)
        self.box.cfg.mkdir(parents=True, mode=0o755)
        (self.box.cfg / "paper.env").write_text(
            "MANUSCRIPT=%s\nSTATE_DIR=%s\n" % (self.box.ms, self.box.state), encoding="utf-8"
        )
        nested = self.box.root / "fresh" / "limn"
        env = dict(self.box.env, LIMN_CONFIG_DIR=str(nested), LIMN_SOURCE_DIR=str(self.box.cfg))
        r = run_limn("token", "create", "paper", "--name", "local", "--save", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "")
        f = nested / "paper.token"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(nested.stat().st_mode), 0o700)
        token = f.read_text(encoding="utf-8")
        self.assertRegex(token, r"^limn_[A-Za-z0-9_-]+\n$")
        self.assertNotIn(token.strip(), r.stderr)
        self.assertIn(str(f), r.stderr)
        self.assertEqual([t["hash"] for t in self.box.tokens()], [access.token_hash(token.strip())])
        self.assertFalse((self.box.cfg / "paper.token").exists())  # never next to the source copy

    def test_the_printed_curl_line_reads_the_file_when_the_config_folder_has_a_space(self):
        """The `$(cat …)` of the message, pasted into a shell, gives the saved token whatever the folder is called."""
        folder = self.box.root / "my conf & co"
        self.box.cfg.rename(folder)
        env = dict(self.box.env, LIMN_CONFIG_DIR=str(folder))
        r = run_limn("token", "create", "paper", "--save", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        command = r.stderr.split("Bearer $(", 1)[1].split(')" <base>', 1)[0]
        read = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(read.stdout, (folder / "paper.token").read_text(encoding="utf-8"), command + read.stderr)

    def test_print_also_prints_the_saved_token(self):
        """--print is the only way --save shows the token, and it is the same one the file holds."""
        r = self.limn("token", "create", "paper", "--save", "--print")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), self.box.token_file.read_text(encoding="utf-8").strip())

    def lose_the_output(self, *args: str) -> subprocess.CompletedProcess:
        """Run limn with a stdout whose reader is gone."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            return subprocess.run(
                [sys.executable, "-m", "limn", *args],
                env=dict(self.box.env, PYTHONPATH=str(SRC)),
                stdin=subprocess.DEVNULL,
                stdout=writer,
                stderr=subprocess.PIPE,
                text=True,
                timeout=60,
                check=False,
            )
        finally:
            os.close(writer)

    def test_a_token_that_could_not_be_printed_is_revoked_again(self):
        """Nobody holds it, and it would be valid for good. With --save the file holds it, so it stays."""
        r = self.lose_the_output("token", "create", "paper")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("was revoked again", r.stderr)
        self.assertNotIn("Exception ignored", r.stderr)
        self.assertEqual(self.box.tokens(), [])
        r = self.lose_the_output("token", "create", "paper", "--save", "--print")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("could not be printed", r.stderr)
        saved = self.box.token_file.read_text(encoding="utf-8").strip()
        self.assertEqual([t["hash"] for t in self.box.tokens()], [access.token_hash(saved)])

    def test_with_a_closed_stderr_the_token_is_alone_on_stdout(self):
        """`TOKEN=$(limn token create paper 2>&-)` holds the token, not the explanation too."""
        command = 'exec "$0" -m limn token create paper 2>&-'
        env = dict(self.box.env, PYTHONPATH=str(SRC))
        r = subprocess.run(
            ["bash", "-c", command, sys.executable], env=env, capture_output=True, text=True, timeout=60, check=False
        )
        self.assertRegex(r.stdout, r"\Alimn_[A-Za-z0-9_-]+\n\Z")

    def test_the_curl_line_of_an_instance_names_its_address(self):
        """`<base>` in a line to copy is a redirection to a shell; where the port is known the line works as it stands."""
        with (self.box.cfg / "paper.env").open("a", encoding="utf-8") as config:
            config.write("PORT=18123\n")
        r = self.limn("token", "create", "paper", "--save")
        self.assertIn(" http://127.0.0.1:18123/pins.md\n", r.stderr)
        self.assertNotIn("<base>", r.stderr)

    def test_the_list_says_when_the_file_is_not_used(self):
        """The other commands refuse a file others can read, or one with a stray space, so its holder must hear of it."""
        self.assertEqual(self.limn("token", "create", "paper", "--save").returncode, 0)
        self.assertNotIn("not used", self.limn("token", "list", "paper").stdout)
        self.box.token_file.chmod(0o644)
        self.assertIn("it is not used", self.limn("token", "list", "paper").stdout)
        self.box.token_file.chmod(0o600)
        self.box.token_file.write_text(
            self.box.token_file.read_text(encoding="utf-8").strip() + " \n", encoding="utf-8"
        )
        listed = self.limn("token", "list", "paper").stdout
        self.assertIn("limn token create paper --save --force", listed)

    def test_existing_file_is_refused_and_no_token_is_created(self):
        """Without --force an existing file stays untouched, and the refusal comes before any token exists."""
        self.box.token_file.write_text("keep me\n", encoding="utf-8")
        r = self.limn("token", "create", "paper", "--save")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already exists", r.stderr)
        self.assertIn("--force", r.stderr)
        self.assertEqual(self.box.token_file.read_text(encoding="utf-8"), "keep me\n")
        self.assertEqual(self.box.tokens(), [])

    def test_force_replaces_the_file_and_names_the_old_token_still_valid(self):
        """--force swaps the file atomically (still 0600) and says the replaced token is still valid until revoked."""
        first = self.limn("token", "create", "paper", "--name", "one", "--save")
        self.assertEqual(first.returncode, 0, first.stderr)
        old = self.box.token_file.read_text(encoding="utf-8")
        r = self.limn("token", "create", "paper", "--name", "two", "--save", "--force")
        self.assertEqual(r.returncode, 0, r.stderr)
        new = self.box.token_file.read_text(encoding="utf-8")
        self.assertNotEqual(new, old)
        self.assertEqual(stat.S_IMODE(self.box.token_file.stat().st_mode), 0o600)
        self.assertIn("still valid", r.stderr)
        self.assertIn("name one", r.stderr)
        self.assertEqual(sorted(t["name"] for t in self.box.tokens()), ["one", "two"])

    def test_save_is_refused_inside_a_git_work_tree_that_does_not_ignore_it(self):
        """A token file never lands in a repository: refused (even with --force) until the repository ignores it."""
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        subprocess.run(["git", "init", "-q", str(self.box.home)], check=True, capture_output=True)
        for force in ((), ("--force",)):
            r = self.limn("token", "create", "paper", "--save", *force)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("git work tree", r.stderr)
            self.assertFalse(self.box.token_file.exists())
        self.assertEqual(self.box.tokens(), [])
        (self.box.home / ".gitignore").write_text("*.token\n", encoding="utf-8")
        r = self.limn("token", "create", "paper", "--save")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.box.token_file.exists())

    def test_save_needs_an_instance_name(self):
        """A plain `limn serve` state dir has no instance, so no token file: --save with --state-dir is refused."""
        r = self.limn("token", "create", "--state-dir", str(self.box.root / "plain"), "--save")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--save needs an instance name", r.stderr)
        self.assertFalse((self.box.root / "plain" / "tokens.json").exists())

    def test_force_and_print_without_save_are_refused(self):
        """--force and --print only mean something with --save; alone they are an error, not silently ignored."""
        for flag in ("--force", "--print"):
            r = self.limn("token", "create", "paper", flag)
            self.assertNotEqual(r.returncode, 0, flag)
            self.assertIn("only go with --save", r.stderr)
        self.assertEqual(self.box.tokens(), [])

    def test_failed_write_revokes_the_new_token(self):
        """When the file cannot be written the token just created is revoked again - no live token nobody holds."""
        if os.geteuid() == 0:
            self.skipTest("root ignores the folder permission this test relies on")
        self.box.cfg.chmod(0o500)
        self.addCleanup(self.box.cfg.chmod, 0o700)
        r = self.limn("token", "create", "paper", "--save")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("revoked again", r.stderr)
        self.assertEqual(self.box.tokens(), [])
        self.assertFalse(self.box.token_file.exists())

    def test_path_prints_the_convention_and_reads_nothing(self):
        """`limn token path` prints <config dir>/<instance>.token, whether or not the file or the instance exists."""
        r = self.limn("token", "path", "paper")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, str(self.box.token_file)))
        r = self.limn("token", "path", "no-such-instance")
        self.assertEqual(r.stdout.strip(), str(self.box.cfg / "no-such-instance.token"))
        r = self.limn("token", "path", "Bad Name")
        self.assertNotEqual(r.returncode, 0)

    def test_list_names_the_token_the_file_holds(self):
        """`limn token list` says which token the token file holds, by id and name only."""
        self.limn("token", "create", "paper", "--name", "ci")
        self.limn("token", "create", "paper", "--name", "local", "--save")
        r = self.limn("token", "list", "paper")
        self.assertIn("holds", r.stdout)
        self.assertIn("(name local)", r.stdout)
        self.assertNotIn(self.box.token_file.read_text(encoding="utf-8").strip(), r.stdout)


class MissingStateFolder(SandboxTest):
    """An instance that was never started, or whose drive is not mounted, has no state folder."""

    def test_a_list_says_that_the_folder_is_not_there(self):
        """There is nothing to list, which is no failure, and the answer says why."""
        folder = self.box.root.resolve() / "never" / "started"
        for command, answer in (("token", "no tokens in"), ("member", "no members in")):
            with self.subTest(command):
                r = self.limn(command, "list", "--state-dir", str(folder))
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertIn(f"{answer} {folder} - that folder is not there", r.stdout)
                self.assertFalse(folder.exists())

    def test_nothing_is_said_to_be_gone_without_naming_the_missing_folder(self):
        """A token or a person that comes back with the drive must not be taken for one that was never there."""
        folder = self.box.root / "drive" / "state"
        for command in (
            ("token", "revoke", "ci"),
            ("member", "remove", "alice@example.com"),
            ("member", "role", "alice@example.com", "viewer"),
        ):
            with self.subTest(command):
                r = self.limn(*command, "--state-dir", str(folder))
                self.assertEqual((r.returncode, r.stdout), (1, ""))
                self.assertIn("that folder is not there", r.stderr)
                self.assertNotIn("Errno", r.stderr)
                self.assertFalse(folder.exists())


class SaveTokenFileReview(SandboxTest):
    """Review findings on --save (PR #26): the repository check, symlinks, and failures that must not leave a live token
    nobody holds or a stray copy of it."""

    def git_repo(self, top: Path, ignore: bool) -> None:
        """A git work tree at top, ignoring *.token or not."""
        subprocess.run(["git", "init", "-q", str(top)], check=True, capture_output=True)
        if ignore:
            (top / ".gitignore").write_text("*.token\n", encoding="utf-8")

    def test_git_environment_cannot_hide_the_repository(self):
        """GIT_DIR / GIT_WORK_TREE in the caller's environment must not make a work tree look like no repository."""
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        self.git_repo(self.box.home, ignore=False)
        env = dict(self.box.env, GIT_DIR=str(self.box.root / "nowhere"), GIT_WORK_TREE=str(self.box.root))
        r = run_limn("token", "create", "paper", "--save", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("git work tree", r.stderr)
        self.assertEqual(self.box.tokens(), [])

    def test_a_config_folder_symlinked_into_a_repository_is_judged_by_that_repository(self):
        """The folder is resolved first: refused if the repository behind the symlink keeps the file, allowed if it
        ignores it."""
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        for ignore in (False, True):
            with self.subTest(ignore=ignore):
                repo = self.box.root / ("repo-%s" % ignore)
                (repo / "limn").mkdir(parents=True)
                self.git_repo(repo, ignore)
                (repo / "limn" / "paper.env").write_text((self.box.cfg / "paper.env").read_text(), encoding="utf-8")
                link = self.box.root / ("cfg-%s" % ignore)
                link.symlink_to(repo / "limn")
                r = run_limn("token", "create", "paper", "--save", env=dict(self.box.env, LIMN_CONFIG_DIR=str(link)))
                self.assertEqual(r.returncode == 0, ignore, r.stderr)
                self.assertEqual((repo / "limn" / "paper.token").exists(), ignore)

    def test_force_over_a_symlink_replaces_the_link_and_never_writes_through_it(self):
        """--force swaps a symlinked token file for a regular one; the file the link pointed at stays as it was."""
        target = self.box.root / "elsewhere.txt"
        target.write_text("not a token\n", encoding="utf-8")
        self.box.token_file.symlink_to(target)
        r = self.limn("token", "create", "paper", "--save", "--force")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.box.token_file.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "not a token\n")
        self.assertEqual(stat.S_IMODE(self.box.token_file.stat().st_mode), 0o600)

    def test_a_failed_revoke_after_a_failed_write_names_the_live_token(self):
        """If even the rollback fails, the error names the token still valid and the command that revokes it."""
        from limn.administration import token_files, tokens
        from limn.administration.targets import CliError

        env = {k: v for k, v in self.box.env.items() if k.startswith(("LIMN_", "XDG_", "HOME"))}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(token_files, "write_token_file", side_effect=PermissionError(13, "Permission denied")),
            mock.patch(
                "limn.administration.token_state.token_revoke",
                side_effect=OSError(28, "No space left on device"),
            ),
            mock.patch.object(sys, "stderr", new_callable=lambda: open(os.devnull, "w")) as err,
        ):
            self.addCleanup(err.close)
            with self.assertRaises(CliError) as cm:
                tokens.cmd_token(["create", "paper", "--save"])
        [entry] = self.box.tokens()
        self.assertIn("still valid", str(cm.exception))
        self.assertIn("limn token revoke paper %s" % entry["id"], str(cm.exception))

    def test_a_failed_replace_leaves_no_copy_of_the_token_behind(self):
        """--force writes a temp file first; when the swap fails the temp file (holding the token) is removed."""
        from limn.administration import token_files

        self.box.token_file.write_text("limn_old\n", encoding="utf-8")
        with mock.patch("os.replace", side_effect=OSError(18, "Invalid cross-device link")), self.assertRaises(OSError):
            token_files.write_token_file(self.box.token_file, "limn_new", replace=True)
        self.assertEqual(sorted(p.name for p in self.box.cfg.iterdir()), ["paper.env", "paper.token"])
        self.assertEqual(self.box.token_file.read_text(encoding="utf-8"), "limn_old\n")


class TokenFileOutlivesFailures(SandboxTest):
    """The token in the file is the only copy there is: it is there whole and to stay, or the file is not there."""

    def save(self, replace=False):
        """Write a token as `limn token create --save` does."""
        token_files.write_token_file(self.box.token_file, "limn_" + "n" * 43, replace)

    def test_the_name_is_there_only_with_the_whole_token_and_lasts_when_the_command_ends(self):
        """At every flush the file is not there or whole; after the last one no loss of power takes it."""
        for replace in (False, True):
            with self.subTest(replace=replace):
                self.box.token_file.unlink(missing_ok=True)
                disk = Disk(self.box.cfg)
                with disk.watching():
                    self.save(replace)
                for told, tree in disk.states():
                    there = tree.get("paper.token", b"")
                    self.assertIn(
                        there, (b"limn_" + b"n" * 43 + b"\n",) if told else (b"", b"limn_" + b"n" * 43 + b"\n")
                    )
                self.assertEqual(stat.S_IMODE(self.box.token_file.stat().st_mode), 0o600)

    def test_a_command_that_ends_while_it_writes_leaves_no_file_that_refuses_the_next_one(self):
        """Killed before the token was on the disk: the next --save is not told that a file exists."""

        def killed(descriptor):
            """The process ends at its first flush."""
            raise KeyboardInterrupt

        with mock.patch.object(os, "fsync", killed), self.assertRaises(KeyboardInterrupt):
            self.save()
        self.assertFalse(self.box.token_file.exists())
        self.save()

    def test_a_write_that_takes_half_is_finished(self):
        """A file system without hard links gets the file written in place, whole also when the system takes less than
        it was given."""
        real = os.write
        half = lambda descriptor, data: real(descriptor, bytes(data)[: max(1, len(data) // 2)])  # noqa: E731
        refused = OSError(errno.EPERM, "Operation not permitted")
        with mock.patch.object(os, "write", half), mock.patch.object(os, "link", side_effect=refused):
            self.save()
        self.assertEqual(self.box.token_file.read_text(encoding="utf-8"), "limn_" + "n" * 43 + "\n")

    def test_what_a_killed_command_left_is_removed_by_the_next_and_a_running_ones_is_not(self):
        """A temporary file holds a token, so it does not stay."""
        ended = subprocess.Popen(["true"])
        ended.wait()
        left = self.box.cfg / (".paper.token.tmp%d.1" % ended.pid)
        running = self.box.cfg / (".paper.token.tmp%d.1" % os.getpid())
        for file in (left, running):
            file.write_text("limn_x\n", encoding="utf-8")
        self.save()
        self.assertEqual((left.exists(), running.exists()), (False, True))

    def test_a_name_that_the_disk_cannot_keep_leaves_no_file(self):
        """The command withdraws the token of a file it could not save, so the file goes too."""
        with (
            mock.patch.object(token_files, "settle_folder", side_effect=OSError(errno.EIO, "Input/output error")),
            self.assertRaises(OSError),
        ):
            self.save()
        self.assertFalse(self.box.token_file.exists())


class RevokeTokenFile(SandboxTest):
    """`limn token revoke` removes the token file that held the revoked token, and only that one."""

    def test_revoking_the_saved_token_removes_its_file(self):
        """An agent would only get 401 from a revoked token, so the file goes with it."""
        self.limn("token", "create", "paper", "--name", "local", "--save")
        r = self.limn("token", "revoke", "paper", "local")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("removed %s" % self.box.token_file, r.stdout)
        self.assertFalse(self.box.token_file.exists())
        self.assertEqual(self.box.tokens(), [])

    def test_revoke_keeps_a_file_it_cannot_read_and_says_so(self):
        """An unreadable token file is kept, and the output says it could not be read (not that it holds another)."""
        if os.geteuid() == 0:
            self.skipTest("root reads mode-000 files")
        self.limn("token", "create", "paper", "--name", "local", "--save")
        self.box.token_file.chmod(0o000)
        self.addCleanup(self.box.token_file.chmod, 0o600)
        r = self.limn("token", "revoke", "paper", "local")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("could not read", r.stdout)
        self.assertTrue(self.box.token_file.exists())

    def test_revoking_another_token_keeps_the_file(self):
        """A file holding a different (still valid) token is kept, and the output says so."""
        self.limn("token", "create", "paper", "--name", "ci")
        self.limn("token", "create", "paper", "--name", "local", "--save")
        r = self.limn("token", "revoke", "paper", "ci")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("kept %s" % self.box.token_file, r.stdout)
        self.assertTrue(self.box.token_file.exists())


# ---------------------------------------------------------------- the server


class ServerTokenFile(AccessBase):
    """The server names the token file (never its content) once it exists, and only to a reader on this machine."""

    def setUp(self):
        super().setUp()
        self.cfg = Path(self.tmp.name) / "cfg"
        self.cfg.mkdir()
        set_config(agent_token_file=self.cfg / "paper.token")

    def token_line(self, md: str) -> str:
        return next(ln for ln in md.splitlines() if ln.startswith(md_render.TOKEN_GUIDANCE))

    def test_pins_md_is_unchanged_until_the_token_file_exists(self):
        """No file (or no file configured): the agent-auth line is exactly the v0.2 TOKEN_GUIDANCE."""
        self.add()
        self.assertEqual(self.token_line(ps.APP.C.pins_md.read_text(encoding="utf-8")), md_render.TOKEN_GUIDANCE)
        set_config(agent_token_file=None)
        self.add()
        self.assertEqual(self.token_line(ps.APP.C.pins_md.read_text(encoding="utf-8")), md_render.TOKEN_GUIDANCE)

    def test_pins_md_adds_the_token_file_clause_once_the_file_exists(self):
        """The clause is appended to the old line: the curl form reading the file, and no token anywhere in pins.md."""
        secret = "limn_" + "s" * 43
        ps.APP.C.access.agent_token_file.write_text(secret + "\n", encoding="utf-8")
        self.add()
        md = ps.APP.C.pins_md.read_text(encoding="utf-8")
        line = self.token_line(md)
        self.assertTrue(line.startswith(md_render.TOKEN_GUIDANCE + " · "))
        self.assertIn(
            "Authorization: Bearer $(cat %s)" % shell_path(ps.APP.C.access.agent_token_file, access.home_or_none()),
            line,
        )
        self.assertNotIn(secret, md)
        self.assertEqual(len([ln for ln in md.splitlines() if ln.startswith(md_render.TOKEN_GUIDANCE)]), 1)

    def test_the_server_never_reads_the_token_file(self):
        """An unreadable (mode 000) token file still counts as present: the server only stats it."""
        if os.geteuid() == 0:
            self.skipTest("root reads mode-000 files, so this cannot show that nothing was read")
        ps.APP.C.access.agent_token_file.write_text("limn_x\n", encoding="utf-8")
        ps.APP.C.access.agent_token_file.chmod(0o000)  # removing it later needs no read either
        self.add()
        self.assertIn("$(cat ", self.token_line(ps.APP.C.pins_md.read_text(encoding="utf-8")))

    def test_an_unsearchable_token_folder_breaks_neither_pins_nor_the_401(self):
        """stat on a file in a folder the server cannot search raises PermissionError; that means "no file", never a
        failed pin write or a 500."""
        if os.geteuid() == 0:
            self.skipTest("root searches any folder")
        ps.APP.C.access.agent_token_file.write_text("limn_x\n", encoding="utf-8")
        self.cfg.chmod(0o000)
        try:
            pid = self.add()
            self.assertEqual(self.token_line(ps.APP.C.pins_md.read_text(encoding="utf-8")), md_render.TOKEN_GUIDANCE)
            set_config(agent_loopback=False)
            code, d = self.call("GET", "/api/pins/%d" % pid)
            self.assertEqual(code, 401, d)
        finally:
            self.cfg.chmod(0o700)

    def test_remote_pins_md_never_names_the_token_file(self):
        """GET /pins.md through the tailnet renders for a reader who cannot reach this machine's files."""
        ps.APP.C.access.agent_token_file.write_text("limn_x\n", encoding="utf-8")
        self.add()
        code, md = get(
            ps,
            "/pins.md",
            {
                "Host": TS_HOST + ":18004",
                "X-Forwarded-For": "100.64.0.9",
                "Tailscale-User-Login": "alice@example.com",
                "Tailscale-User-Name": "Alice Kim",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(self.token_line(md), md_render.TOKEN_GUIDANCE)
        code, md = get(ps, "/pins.md")  # the local reader does get it
        self.assertIn("$(cat ", self.token_line(md))

    def test_headerless_local_request_gets_401_naming_the_token_file_when_the_loopback_agent_is_off(self):
        """AGENT_LOOPBACK=0: 401 whose text starts with the v0.2 message, then the file and how to create it."""
        set_config(agent_loopback=False)
        code, d = self.call("GET", "/api/pins")
        self.assertEqual(code, 401)
        self.assertEqual(self.last_headers.get("www-authenticate"), 'Bearer realm="limn"')
        self.assertTrue(d["error"].startswith(UNAUTHENTICATED))
        self.assertIn("$(cat %s)" % shell_path(ps.APP.C.access.agent_token_file, access.home_or_none()), d["error"])
        self.assertIn("limn token create paper --save", d["error"])
        ps.APP.C.access.agent_token_file.write_text("limn_x\n", encoding="utf-8")
        code, d = self.call("GET", "/api/pins")
        self.assertEqual(code, 401)
        self.assertNotIn("--save", d["error"])  # the file exists: no need to create it

    def test_proxied_headerless_request_gets_no_local_file_hint(self):
        """Through a proxy the request is not from this machine: the plain 401 text, no local path."""
        set_config(agent_loopback=False)
        code, d = self.call("GET", "/api/pins", headers={"Host": "127.0.0.1:18999", "X-Forwarded-For": "100.64.0.9"})
        self.assertEqual((code, d["error"]), (401, UNAUTHENTICATED))

    def test_revoked_token_from_the_file_is_401(self):
        """A token read from a token file is an ordinary token: revoked means 401, never a fallback to another identity."""
        set_config(agent_loopback=False)
        entry, tok = token_create(ps.APP.C.state, "local")
        self.assertEqual(self.call("GET", "/api/pins", token=tok)[0], 200)
        token_revoke(ps.APP.C.state, entry["id"])
        code, d = self.call("GET", "/api/pins", token=tok)
        self.assertEqual(code, 401)
        self.assertIn("폐기", d["error"])

    def test_agent_token_file_flag_defaults_to_the_environment(self):
        """limn run passes the path in LIMN_AGENT_TOKEN_FILE (argv stays as in v0.1); --agent-token-file overrides it."""
        env = dict(os.environ, LIMN_AGENT_TOKEN_FILE="/x/paper.token")
        code = (
            "import sys; sys.path.insert(0, %r); from limn import server as s; "
            "a = s.build_arg_parser().parse_args(['--manuscript', 'm'] + sys.argv[1:]); print(a.agent_token_file)"
            % str(SRC)
        )

        def parsed(*args: str) -> str:
            return subprocess.run(
                [sys.executable, "-c", code, *args], capture_output=True, text=True, env=env, timeout=60, check=False
            ).stdout.strip()

        self.assertEqual(parsed(), "/x/paper.token")
        self.assertEqual(parsed("--agent-token-file", "/y/other.token"), "/y/other.token")

    def test_shell_path_uses_a_tilde_only_for_a_plain_path_under_home(self):
        """The shown path must work pasted into a shell: ~/rest when safe to leave unquoted, else quoted absolute."""
        home = Path("/home/u")
        self.assertEqual(shell_path(Path("/home/u/.config/limn/p.token"), home), "~/.config/limn/p.token")
        self.assertEqual(shell_path(Path("/srv/limn/p.token"), home), "/srv/limn/p.token")
        self.assertEqual(shell_path(Path("/home/u/my dir/p.token"), home), "'/home/u/my dir/p.token'")
        self.assertEqual(shell_path(Path("/home/u/p.token"), None), "/home/u/p.token")


# ---------------------------------------------------------------- the instance manager against a real server


def free_port() -> int:
    """A loopback port nothing listens on right now."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


MINIMAL_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj "
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
)


@unittest.skipUnless(shutil.which("bash") and shutil.which("curl"), "needs bash and curl")
class InstanceManagerProbes(SandboxTest):
    """`limn status` / `limn start` ask a real server (view-only PDF document, no TeX needed) the way agents must once
    AGENT_LOOPBACK=0: with the token file, on curl's stdin. systemctl and tailscale are stubs; nothing on the host
    changes."""

    def setUp(self):
        """Give every probe its own process, config, stub adapters and diagnostic output."""
        super().setUp()
        (self.box.ms / "paper.pdf").write_bytes(MINIMAL_PDF)
        self.port = free_port()
        stubs = self.box.root / "bin"
        stubs.mkdir()
        self.curl_log = self.box.root / "curl.log"
        self.curl_stdin = self.box.root / "curl.stdin"
        real_curl = shutil.which("curl")
        (stubs / "systemctl").write_text(
            '#!/usr/bin/env bash\ncase " $* " in *" is-active "*) echo active;; '
            '*" is-enabled "*) echo enabled;; *" show "*) echo 1;; esac\nexit 0\n'
        )
        (stubs / "tailscale").write_text("#!/usr/bin/env bash\nexit 1\n")
        # Logs argv, and stdin when curl is told to read headers from it (-H @-), then runs the real curl.
        (stubs / "curl").write_text(
            '#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >> %s\n'
            'if [[ " $* " == *" @- "* ]]; then in=$(cat); printf "%%s\\n" "$in" >> %s; '
            'exec %s "$@" <<< "$in"; fi\nexec %s "$@"\n' % (self.curl_log, self.curl_stdin, real_curl, real_curl)
        )
        for f in stubs.iterdir():
            f.chmod(0o755)
        self.box.env.update(
            PATH="%s:%s" % (stubs, os.environ.get("PATH", "")),
            XDG_RUNTIME_DIR=str(self.box.root),
            LIMN_USER_UNIT_DIR=str(self.box.root / "units"),
            LIMN_WAIT="20",
            LIMN_LEDGER=str(self.box.root / "ledger.txt"),
        )
        self.write_config()

    def write_config(self) -> None:
        """The instance config, for the current self.port."""
        (self.box.cfg / "paper.env").write_text(
            "MANUSCRIPT=%s\nDOCS=main=Paper:paper.pdf\nPORT=%d\nTS_PORT=%d\nSTATE_DIR=%s\nEXTRA_ARGS=--no-build\n"
            % (self.box.ms, self.port, self.port - 100, self.box.state),
            encoding="utf-8",
        )

    def serve(self, loopback_agent: bool) -> None:
        """Start one real server and retain its refusal or stalled stack when it cannot listen.

        Keep the existing 30-second readiness budget. A stack dump before that deadline diagnoses a live child;
        an exited child reports its actual output immediately. Cleanup stops the process before closing its log.
        """
        log_path = self.box.root / "server-startup.log"
        output = log_path.open("wb")
        self.addCleanup(output.close)
        script = '''
import faulthandler
import runpy
import sys

faulthandler.dump_traceback_later(25)
namespace = runpy.run_path(sys.argv.pop(1), run_name="limn_probe_server")
entry = namespace["main"]
listen = entry.__globals__["listen"]
refused = namespace["StartupRefused"]

def listen_with_readiness(app):
    """Report readiness only after this child's own listener has bound and activated."""
    result = listen(app)
    if not isinstance(result, refused):
        print("LIMN_PROBE_LISTENING", flush=True)
    return result

entry.__globals__["listen"] = listen_with_readiness
entry()
'''
        args = [
            sys.executable,
            "-u",
            "-c",
            script,
            str(SRC / "limn" / "server.py"),
            "--manuscript",
            str(self.box.ms),
            "--doc",
            "main=Paper:paper.pdf",
            "--port",
            str(self.port),
            "--state-dir",
            str(self.box.state),
            "--no-build",
        ]
        if not loopback_agent:
            args.append("--no-agent-loopback")
        proc = subprocess.Popen(args, stdout=output, stderr=subprocess.STDOUT, env=self.box.env)
        self.addCleanup(stop_server_process, proc)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and proc.poll() is None:
            if "LIMN_PROBE_LISTENING" in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", self.port)) == 0:
                        return
            time.sleep(0.1)
        failure = "the server did not listen within 30 s" if proc.poll() is None else "the server exited"
        self.fail(
            "%s (status %s, interpreter %s):\n%s"
            % (failure, proc.returncode, sys.executable, log_path.read_text(encoding="utf-8", errors="replace"))
        )

    def test_startup_failure_reports_the_child_refusal(self):
        """An invalid instance must expose the server's refusal instead of hiding it behind a generic retry error."""
        (self.box.ms / "paper.pdf").unlink()
        with self.assertRaisesRegex(AssertionError, r"--doc main:.*paper\.pdf"):
            self.serve(loopback_agent=True)

    def test_another_listener_cannot_satisfy_child_readiness(self):
        """A real unrelated listener cannot make a child that refuses the occupied port look ready."""
        with socket.socket() as unrelated:
            unrelated.bind(("127.0.0.1", 0))
            unrelated.listen()
            self.port = unrelated.getsockname()[1]
            self.write_config()
            with self.assertRaisesRegex(AssertionError, "already in use"):
                self.serve(loopback_agent=True)

    def sent_tokens(self) -> str:
        """What curl read from stdin (the headers the instance manager sent), '' if nothing."""
        return self.curl_stdin.read_text(encoding="utf-8") if self.curl_stdin.exists() else ""

    def status_local_line(self) -> tuple:
        r = self.limn("status", "paper")
        self.assertEqual(r.returncode, 0, r.stderr)
        return next(ln for ln in r.stdout.splitlines() if ln.strip().startswith("local")), r

    def test_status_is_200_with_the_loopback_agent_on_and_no_token_file(self):
        """The v0.1 path still works: a headerless probe answers 200."""
        self.serve(loopback_agent=True)
        line, r = self.status_local_line()
        self.assertTrue(line.endswith("→ 200"), line)
        self.assertIn("token file   none", r.stdout)

    def test_status_sends_the_token_file_when_the_loopback_agent_is_off(self):
        """AGENT_LOOPBACK=0 plus a saved token: 200, and the token never appears on curl's command line."""
        self.serve(loopback_agent=False)
        self.assertEqual(self.limn("token", "create", "paper", "--save").returncode, 0)
        line, r = self.status_local_line()
        self.assertTrue(line.endswith("→ 200"), (line, r.stderr))
        token = self.box.token_file.read_text(encoding="utf-8").strip()
        log = self.curl_log.read_text(encoding="utf-8")
        self.assertIn("-H @-", log)
        self.assertNotIn(token, log)
        self.assertEqual(set(self.sent_tokens().splitlines()), {"Authorization: Bearer " + token})

    def test_a_proxy_in_the_environment_is_not_asked_about_the_local_server(self):
        """http_proxy without no_proxy: the server itself answers, and the proxy hears neither the question nor the token."""
        self.serve(loopback_agent=False)
        self.assertEqual(self.limn("token", "create", "paper", "--save").returncode, 0)
        with socket.socket() as proxy:
            proxy.bind(("127.0.0.1", 0))
            proxy.listen()
            address = "http://127.0.0.1:%d" % proxy.getsockname()[1]
            for name in ("no_proxy", "NO_PROXY"):
                self.box.env.pop(name, None)
            self.box.env.update(http_proxy=address, all_proxy=address)
            line, r = self.status_local_line()
            self.assertTrue(line.endswith("→ 200"), (line, r.stderr))
            proxy.setblocking(False)
            with self.assertRaises(BlockingIOError):
                proxy.accept()

    def test_status_explains_a_401_without_a_token_file(self):
        """AGENT_LOOPBACK=0 and no token file: the 401 is reported with the command that fixes it."""
        self.serve(loopback_agent=False)
        line, _ = self.status_local_line()
        self.assertIn("→ 401", line)
        self.assertIn("limn token create paper --save", line)

    def test_status_reports_a_revoked_token_in_the_file(self):
        """A file whose token was revoked behind the CLI's back: 401, pointing at --force to replace it."""
        self.serve(loopback_agent=False)
        self.limn("token", "create", "paper", "--name", "local", "--save")
        token_revoke(self.box.state, "local")  # the file stays: not revoked through the CLI
        line, _ = self.status_local_line()
        self.assertIn("→ 401", line)
        self.assertIn("refused", line)
        self.assertIn("--force", line)

    def test_a_token_file_open_to_others_is_not_used(self):
        """Mode 0644 is refused with a warning naming chmod 600, and the probe goes without it (401)."""
        self.serve(loopback_agent=False)
        self.limn("token", "create", "paper", "--save")
        self.box.token_file.chmod(0o644)
        line, r = self.status_local_line()
        self.assertIn("→ 401", line)
        self.assertIn("chmod 600", r.stderr)
        self.assertNotIn(
            self.box.token_file.read_text(encoding="utf-8").strip(), self.curl_log.read_text(encoding="utf-8")
        )
        self.assertEqual(self.sent_tokens(), "")
        self.assertIn("chmod 600", line)  # the fix that works: not a plain --save
        self.assertNotIn("token file   none", r.stdout)

    def test_a_symlinked_or_malformed_token_file_is_not_used(self):
        """A symlink (it could point into a repository) or a file that is not one token line is refused."""
        self.serve(loopback_agent=False)
        self.limn("token", "create", "paper", "--save")
        real = self.box.root / "elsewhere.token"
        self.box.token_file.rename(real)
        self.box.token_file.symlink_to(real)
        _, r = self.status_local_line()
        self.assertIn("not a regular file", r.stderr)
        real.unlink()  # dangling: still there, never "none"
        line, r = self.status_local_line()
        self.assertNotIn("token file   none", r.stdout)
        self.assertIn("--force", line)
        self.box.token_file.unlink()
        self.box.token_file.write_text("limn_x\nX-Injected: 1\n", encoding="utf-8")
        self.box.token_file.chmod(0o600)
        _, r = self.status_local_line()
        self.assertIn("does not hold one", r.stderr)
        self.assertEqual(self.sent_tokens(), "")  # nothing went to curl, let alone the 2nd line

    def test_the_token_goes_only_to_a_port_this_account_listens_on(self):
        """While an instance is down another account could hold its (predictable) port: the token is sent only when
        every listener on the port is this account's. /proc/net/tcp (Linux) and lsof (macOS) are both checked."""
        self.serve(loopback_agent=False)
        self.assertEqual(self.limn("token", "create", "paper", "--save").returncode, 0)
        me = os.getuid()
        other = me + 4242
        net = self.box.root / "net"
        net.mkdir()
        head = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        row = "   0: 0100007F:%04X 00000000:0000 0A 00000000:00000000 00:00000000 00000000 %5d        0 1 1 0\n"
        (net / "tcp").write_text(head + row % (self.port, other), encoding="utf-8")
        (net / "tcp6").write_text(head, encoding="utf-8")
        self.box.env["LIMN_PROC_NET"] = str(net)
        line, r = self.status_local_line()
        self.assertEqual(self.sent_tokens(), "", "the token went to another account's listener")
        self.assertIn("not sent", r.stdout)
        (net / "tcp").write_text(head + row % (self.port, me) + row % (self.port, other), encoding="utf-8")
        self.status_local_line()
        self.assertEqual(self.sent_tokens(), "", "another account listens there too")
        (net / "tcp").write_text(head + row % (self.port, me), encoding="utf-8")
        line, _ = self.status_local_line()
        self.assertTrue(line.endswith("→ 200"), line)
        # lsof (no /proc/net): only this account's listeners count, and none of another account may share the port
        self.curl_stdin.unlink()
        (net / "tcp").unlink()
        stubs = self.box.root / "bin"
        for mine, others, sent in (("", "", False), ("123", "456", False), ("123", "", True)):
            (stubs / "lsof").write_text(
                '#!/usr/bin/env bash\ncase " $* " in *" -u ^"*) printf "%s";; *) printf "%s";; esac\n' % (others, mine)
            )
            (stubs / "lsof").chmod(0o755)
            with self.subTest(mine=mine, others=others):
                line, _ = self.status_local_line()
                self.assertEqual(bool(self.sent_tokens()), sent, line)
            if self.curl_stdin.exists():
                self.curl_stdin.unlink()

    def test_snippet_paths_work_when_pasted_into_a_shell(self):
        """limn snippet's token file path survives a space (quoted, like the server's shell_path), and HOME unset or
        empty never turns an absolute path into ~/…"""
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        spaced = self.box.home / "my cfg"
        spaced.mkdir()
        (spaced / "paper.env").write_text((self.box.cfg / "paper.env").read_text(), encoding="utf-8")
        (spaced / "paper.token").write_text("limn_abc\n", encoding="utf-8")
        for home in (str(self.box.home), ""):
            with self.subTest(home=home):
                env = dict(self.box.env, LIMN_CONFIG_DIR=str(spaced), HOME=home)
                out = run_limn("snippet", "paper", env=env).stdout
                shown = out.split("Bearer $(cat ", 1)[1].split(")", 1)[0]
                self.assertFalse(home == "" and shown.startswith("~"), shown)
                read = subprocess.run(
                    ["bash", "-c", "cat %s" % shown],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=dict(os.environ, HOME=str(self.box.home)),
                )
                self.assertEqual(read.stdout, "limn_abc\n", shown)

    def test_the_snippet_names_a_file_that_every_shell_reads_in_any_locale(self):
        """Bash's own quoting writes Hangul as $'\\355…' under LC_ALL=C, which sh does not read."""
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        folder = self.box.home / "내 설정 it's"
        self.box.cfg.rename(folder)
        (folder / "paper.token").write_text("limn_abc\n", encoding="utf-8")
        for locale in ("C.UTF-8", "C"):
            env = dict(self.box.env, LIMN_CONFIG_DIR=str(folder), LC_ALL=locale)
            shown = run_limn("snippet", "paper", env=env).stdout.split("Bearer $(cat ", 1)[1].split(')"', 1)[0]
            for shell in ("sh", "bash"):
                with self.subTest(locale=locale, shell=shell):
                    read = subprocess.run([shell, "-c", "cat %s" % shown], capture_output=True, text=True, check=False)
                    self.assertEqual(read.stdout, "limn_abc\n", shown)

    def test_the_snippet_gives_no_address_that_leads_nowhere(self):
        """limn publishes no --auth local instance, so its tailnet address would lead an agent nowhere; and a folder that
        is not there now is not a folder without a repository."""
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        with (self.box.cfg / "paper.env").open("a", encoding="utf-8") as config:
            config.write("AUTH=local\n")
        out = self.limn("snippet", "paper").stdout
        self.assertIn("Viewer: http://127.0.0.1:%d/ on the machine that serves it" % self.port, out)
        self.assertNotIn("ts.net", out)
        self.assertNotIn("LIMN_TOKEN", out)
        self.assertIn("is not a git repo", out)
        shutil.rmtree(self.box.ms)
        r = self.limn("snippet", "paper")
        self.assertIn("the manuscript folder is not there", r.stderr)
        self.assertNotIn("is not a git repo", r.stdout)

    def test_the_printed_lines_for_this_machine_give_no_proxy_the_token(self):
        """An agent copies them into a shell whose http_proxy names a company's proxy: curl would send it the request with
        the token in it, also one to 127.0.0.1."""
        if not shutil.which("git") or not shutil.which("curl"):
            self.skipTest("git or curl is not installed")
        saved = self.limn("token", "create", "paper", "--save").stderr
        snippet = self.limn("snippet", "paper").stdout
        lines = [line for text in (saved, snippet) for line in re.findall(r"curl [^`\n]*pins\.md", text)]
        local = [line.replace("<base>", "http://127.0.0.1:9") for line in lines if "Bearer $(cat " in line]
        self.assertEqual(len(local), 2, lines)
        for line in local:
            with self.subTest(line=line), socket.create_server(("127.0.0.1", 0)) as proxy:
                env = dict(os.environ, http_proxy="http://127.0.0.1:%d" % proxy.getsockname()[1], no_proxy="")
                env.pop("NO_PROXY", None)
                command = line.replace("curl ", "curl -m 2 ", 1)
                subprocess.run(
                    ["bash", "-c", command], env=env, stdin=subprocess.DEVNULL, capture_output=True, check=False
                )
                proxy.setblocking(False)
                with self.assertRaises(BlockingIOError):
                    proxy.accept()

    def test_start_stops_waiting_at_a_401(self):
        """`limn start` with AGENT_LOOPBACK=0 and no token: warns at the 401 instead of waiting out LIMN_WAIT, which asks the
        server once for each of its seconds. The questions are counted: how long the command takes is the machine's load."""
        self.serve(loopback_agent=False)
        r = self.limn("start", "paper", "--no-serve")
        asked = self.curl_log.read_text(encoding="utf-8").splitlines()
        self.assertLess(len(asked), int(self.box.env["LIMN_WAIT"]), asked)
        self.assertIn("answers 401", r.stderr)
        self.assertIn("limn token create paper --save", r.stderr)
        self.assertEqual(self.limn("token", "create", "paper", "--save").returncode, 0)
        r = self.limn("start", "paper", "--no-serve")
        self.assertIn("127.0.0.1:%d 200" % self.port, r.stdout)


if __name__ == "__main__":
    unittest.main()
