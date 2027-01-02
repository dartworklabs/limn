"""How every git process Limn starts is run (docs/handbook/build-sync.md §git 프로세스).

A git call must never wait for a person and never act on a repository other than the one it names. So each git
process gets:

- an argument list, never a shell string, and a timeout the caller must choose;
- no stdin (/dev/null) and a new session, so it has no controlling terminal: neither git nor the ssh it runs for a
  fetch can open /dev/tty to ask for a password, a passphrase or a host key;
- GIT_TERMINAL_PROMPT=0, so git fails at once where it would have asked for HTTPS credentials, and no program that asks
  in a window instead: an empty GIT_ASKPASS, which git reads before core.askPass and SSH_ASKPASS, and for ssh no
  SSH_ASKPASS (SSH_ASKPASS_REQUIRE=never). The remote watch would open that window every minute;
- the server's environment without its GIT_* variables. GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE, GIT_OBJECT_DIRECTORY,
  GIT_CONFIG_* and the rest would point git at another repository or add configuration the manuscript does not have.
  Kept are the ssh transport settings (GIT_SSH_COMMAND, GIT_SSH,
  GIT_SSH_VARIANT): the systemd unit sets GIT_SSH_COMMAND to make ssh fail instead of prompting, and an operator may
  name a deploy key there. Everything else - HOME, PATH, SSH_AUTH_SOCK, the locale, proxy settings - passes unchanged;
- GIT_OPTIONAL_LOCKS=0, so that a status never holds the index lock a person's `git commit` needs at that moment;
- UNATTENDED, the settings that keep git from starting a program of the account or the repository, or from waiting;
- PLAIN_OUTPUT, the display settings its output is read with. git still reads the account's and the repository's
  configuration (credentials, remotes, safe.directory), and a person's colour or prefix settings there would otherwise
  change the patches and history rows Limn reads.

run_git() is the one call for commands whose whole output is read; open_git() starts one whose output is streamed;
git_until() runs one that may take minutes and has to end with the server;
git_command() and git_env() are for limn.revisions.git_service's bounded reader, which runs git and the comparison-build sandbox
through the same pipe loop. Credential helpers and filters (Git LFS) configured in git keep working; only prompts, hooks
and the file monitor are off.

A git call inside a read scope (a GET) gets the read-only environment by itself (limn.platform.effects.is_reading). The
maintenance run reads history outside any read scope - the translation pairs' lag list - and names that environment
itself: read_git(), or read_only=True on run_git() and git_env().
"""

from __future__ import annotations

import contextlib
import errno
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import BinaryIO

from limn.platform.effects import is_reading
from limn.platform.files import led_elsewhere
from limn.platform.process import end_group, ends_with_limn

GIT_TIMEOUT = 30  # seconds - one git call (a history read, a diff, a --git-pull fetch)

# GIT_* variables of the server's environment that reach git: the ssh transport the operator chose.
KEPT_GIT_VARS = frozenset({"GIT_SSH_COMMAND", "GIT_SSH", "GIT_SSH_VARIANT"})

# The configuration that decides how git spells a commit, a patch and a file name, as every reader of git's output here
# (and the viewer, which splits a patch into its files) expects it. core.quotePath is off because git's default writes a
# name outside ASCII as octal escapes.
PLAIN_OUTPUT = (
    "color.diff=false",
    "core.abbrev=auto",
    "core.quotePath=false",
    "diff.dstPrefix=b/",  # read by git 2.45 and later, as diff.srcPrefix; an older one ignores both
    "diff.noprefix=false",
    "diff.orderFile=/dev/null",  # git's way to say none; a file that is not there makes every diff fail
    "diff.srcPrefix=a/",
    "diff.submodule=short",
    "diff.suppressBlankEmpty=false",
    "i18n.logOutputEncoding=UTF-8",
    "log.diffMerges=separate",  # what -m means: git's own default, a merge against each parent (git 2.32 and later). It
    # is asked for as -m, which every git has; --diff-merges=separate needs git 2.31
    "log.follow=false",
    "log.showRoot=true",
    "log.showSignature=false",
)

# The configuration that lets git work with nobody there. Hooks and the file monitor are programs for a person's own git,
# and core.hooksPath can name a folder the repository's commits fill: one that hangs would hold a pull, and with it every
# build, for as long as a merge may take. A setting this git does not know is ignored.
UNATTENDED = (
    "core.fsmonitor=false",
    "core.hooksPath=/dev/null",
    "credential.interactive=false",  # read by credential helpers: no browser window of theirs
)


def git_env(
    environ: Mapping[str, str] | None = None, extra: Mapping[str, str] | None = None, read_only: bool = False
) -> dict[str, str]:
    """The environment of a git process: environ (default os.environ) without GIT_* variables other than
    KEPT_GIT_VARS and without SSH_ASKPASS, with no way to ask a person and no optional lock, then extra (e.g. LC_ALL=C).
    HTTP reads - and a caller that asks for it with read_only - finally impose non-overridable read restrictions."""
    source = os.environ if environ is None else environ
    env = {k: v for k, v in source.items() if not k.startswith("GIT_") or k in KEPT_GIT_VARS}
    env.pop("SSH_ASKPASS", None)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="", SSH_ASKPASS_REQUIRE="never", GIT_OPTIONAL_LOCKS="0")
    env.update(extra or {})
    if read_only or is_reading():
        # Git 2.43 ignores GIT_NO_LAZY_FETCH. An empty protocol allowlist denies
        # every transport (including file and remote helpers) before a promisor
        # fetch can receive/store objects, regardless of configured remotes or
        # protocol.*.allow. Overriding remote.*.promisor=false is insufficient:
        # 2.43 accumulates promisor entries, and partialCloneFilter adds them too.
        # https://github.com/git/git/blob/v2.43.0/promisor-remote.c
        # https://github.com/git/git/blob/v2.43.0/transport.c
        env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0")
    return env


def git_command(args: Sequence[str]) -> list[str]:
    """git with PLAIN_OUTPUT and UNATTENDED, then args. Raises TypeError for a single string: a command line is a list, never parsed
    by a shell or split on spaces (a str is a Sequence[str] of its characters, so the type alone does not stop it)."""
    if isinstance(args, str):
        raise TypeError("git arguments are a list, not a string: %r" % args)
    return ["git", *(part for setting in (*PLAIN_OUTPUT, *UNATTENDED) for part in ("-c", setting)), *args]


def run_git(
    args: Sequence[str],
    cwd: Path | str,
    timeout: float,
    extra_env: Mapping[str, str] | None = None,
    read_only: bool = False,
    *,
    environ: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `git <args>` in cwd and wait at most timeout seconds; stdout and stderr are captured as text. The exit
    status is the caller's to read (never raises for it). Raises subprocess.TimeoutExpired when git runs out of time -
    git and every process it started (the ssh of a fetch, a remote helper) are killed first (limn.platform.process.
    end_group) - and OSError (git missing, cwd missing), as subprocess.run does, and also when a link took cwd's place in a
    manuscript that is to stay where it is (limn.platform.files.led_elsewhere).

    An isolated operation can supply its own base environ instead of inheriting os.environ. Both pass through git_env
    before launch, including its read-scope restrictions.

    What a git that may write prints goes to files, not to pipes: a merge that takes seconds says how far it is, and
    when Limn is killed meanwhile a pipe without a reader would end it with the new files under the old commit. It gets to
    its end alone. A git that only reads (read_only, or in a read scope) has pipes, and ends with Limn.

    Both outputs are read as UTF-8 whatever the locale, and bytes that are not (a commit message an importer stored in
    another encoding) never raise: each reads as U+FFFD, so the text can go into an answer. read_only gives git the
    read-only environment outside a read scope too (git_env) and keeps such a byte as a surrogate escape, and a CR as
    it is, instead: its callers name files by what they read and count lines as git does. Elsewhere CRLF and a lone CR
    read as LF."""
    command = git_command(args)
    with contextlib.ExitStack() as opened:
        files = [] if read_only or is_reading() else [opened.enter_context(tempfile.TemporaryFile()) for _ in range(2)]
        stdout, stderr = files or (subprocess.PIPE, subprocess.PIPE)
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            env=git_env(environ=environ, extra=extra_env, read_only=read_only),
            start_new_session=True,
        )
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            end_group(process)
            raise subprocess.TimeoutExpired(command, timeout) from None
        except BaseException:
            end_group(process)
            raise
        if files:
            out, err = (_written(file) for file in files)
    if led_elsewhere(Path(cwd)):
        raise NotADirectoryError(errno.ENOTDIR, "a link took the folder's place", str(cwd))
    if read_only:
        texts = [data.decode("utf-8", "surrogateescape") for data in (out, err)]
    else:
        texts = [data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n") for data in (out, err)]
    return subprocess.CompletedProcess(command, process.returncode, *texts)


def _written(file: BinaryIO) -> bytes:
    """All that a program wrote to file."""
    file.seek(0)
    return file.read()


def git(args: Sequence[str], cwd: Path | str, timeout: float = GIT_TIMEOUT) -> tuple[int | None, str, str]:
    """Run trusted Git arguments without a shell or prompt and return (returncode, stdout, stderr).

    Preserve output for any exit status, bytes that are not UTF-8 as U+FFFD (run_git); normalize timeout and startup
    failure to (None, "", "").
    Callers own argument construction and repository scope; invalid argument types still raise TypeError.
    """
    try:
        r = run_git(args, cwd, timeout)
        return r.returncode, r.stdout, r.stderr
    except (subprocess.TimeoutExpired, OSError):
        return None, "", ""


def read_git(args: Sequence[str], cwd: Path | str, timeout: float) -> tuple[int | None, str, str]:
    """git(), with the read-only environment named explicitly (run_git with read_only): for the maintenance run's
    history reads, outside any read scope. git then takes no optional lock (no index refresh), fetches no missing object
    of a partial clone and opens no transport, so the manuscript repository is never written."""
    try:
        r = run_git(args, cwd, timeout, read_only=True)
        return r.returncode, r.stdout, r.stderr
    except (subprocess.TimeoutExpired, OSError):
        return None, "", ""


def git_until(
    stop: threading.Event, args: Sequence[str], cwd: Path | str, timeout: float, silence: float
) -> int | None:
    """Run `git <args>` in cwd, for as long as timeout seconds, for a caller that is told to stop by `stop`: its exit
    status, or None when it ran out of time, wrote nothing to stderr for `silence` seconds, could not start, or `stop`
    was set first. git is then killed with every process it started, and it does not outlive Limn either
    (limn.platform.process.ends_with_limn). A command is asked to say how far it is (`--progress`), or is taken for one
    that hangs. What it prints is discarded."""
    try:
        with (
            tempfile.TemporaryFile() as said,
            ends_with_limn(
                lambda: subprocess.Popen(
                    git_command(args),
                    cwd=str(cwd),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=said,
                    env=git_env(),
                    start_new_session=True,
                    text=True,
                )
            ) as process,
        ):
            heard = time.monotonic()
            deadline, length = heard + timeout, 0
            while process.poll() is None:
                now, before, length = time.monotonic(), length, os.fstat(said.fileno()).st_size
                if length != before:
                    heard = now
                if now >= min(deadline, heard + silence) or stop.wait(0.2):
                    end_group(process)
                    return None
            return process.returncode
    except OSError:
        return None


def open_git(args: Sequence[str], cwd: Path | str) -> subprocess.Popen[bytes]:
    """Start `git <args>` in cwd with stdout as a byte pipe and stderr discarded, for a caller that reads the output
    itself and bounds its size and time (it owns the process: read, then wait or kill). Raises OSError when git cannot
    start."""
    return subprocess.Popen(
        git_command(args),
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=git_env(),
        start_new_session=True,
    )
