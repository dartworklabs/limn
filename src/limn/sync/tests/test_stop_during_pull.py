"""A server told to stop while git writes a pulled commit's files leaves the manuscript whole.

Run: uv run pytest -q src/limn/sync/tests/test_stop_during_pull.py
"""

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from limn.platform.git import git_env

SRC = Path(__file__).resolve().parents[3]
IDENTITY = ("-c", "user.name=Alice", "-c", "user.email=alice@example.com")


def git(cwd: Path, *args: str) -> str:
    """What `git <args>` in cwd prints; it must succeed."""
    done = subprocess.run(["git", *IDENTITY, *args], cwd=cwd, env=git_env(), capture_output=True, text=True, check=True)
    return done.stdout.strip()


def behind_its_upstream(tmp_path: Path, suffix: str = ".md") -> tuple[Path, Path]:
    """A manuscript of the files a and b whose upstream has one commit more, and the file that appears once git writes that
    commit's b: a filter, as Git LFS has one, takes half a minute the first time, when a is already the new one."""
    paper, other, writing = tmp_path / "paper", tmp_path / "other", tmp_path / "writing"
    paper.mkdir()
    git(paper, "init", "-q", "-b", "main")
    (paper / ".gitattributes").write_text("b%s filter=slow\n" % suffix, encoding="utf-8")
    for name in ("a" + suffix, "b" + suffix):
        (paper / name).write_text("old\n", encoding="utf-8")
    git(paper, "add", "-A")
    git(paper, "commit", "-qm", "first")
    git(tmp_path, "clone", "-q", "--bare", "paper", "up.git")
    git(tmp_path, "clone", "-q", "up.git", "other")
    for name in ("a" + suffix, "b" + suffix):
        (other / name).write_text("new\n", encoding="utf-8")
    git(other, "commit", "-qam", "second")
    git(other, "push", "-q", "origin", "main")
    git(paper, "remote", "add", "origin", str(tmp_path / "up.git"))
    git(paper, "fetch", "-q", "origin")
    git(paper, "branch", "-q", "-u", "origin/main")
    git(paper, "config", "filter.slow.clean", "cat")
    git(paper, "config", "filter.slow.smudge", "[ -e '{0}' ] || {{ touch '{0}'; sleep 30; }}; cat".format(writing))
    return paper, writing


def process_groups_of(folder: Path) -> set[int]:
    """The groups of the git processes at work in this folder."""
    found = subprocess.run(["pgrep", "-f", "git .*%s" % folder], capture_output=True, text=True, check=False)
    groups = set()
    for pid in found.stdout.split():
        try:
            groups.add(os.getpgid(int(pid)))
        except ProcessLookupError:
            continue
    return groups - {os.getpgid(0)}


# A server at work, and one that is still starting: its summary, the last step before it listens, takes long. It does so in
# short steps, as a server at work looks up twice a second: a signal to a process that stands still may wake any of its
# threads, and Python answers it only once the main thread has ended the call it is in.
SERVING = "from limn.server import main; main()"
STARTING = (
    "import time; from limn import server; "
    "server.report = lambda *_: [time.sleep(0.05) for _ in range(600)]; server.main()"
)


@contextlib.contextmanager
def stopped_while_writing(paper: Path, writing: Path, command: list[str], told: signal.Signals) -> Iterator[None]:
    """Run a Python program on the manuscript paper, tell it and the git it started to end as soon as git writes the
    slow file, and let the body look at what is left once it has ended by itself, soon."""
    home = paper.parent
    kept = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_", "GIT_"))}
    with subprocess.Popen(
        [sys.executable, "-c", *command],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=kept | {"HOME": str(home), "PYTHONPATH": str(SRC)},
    ) as run:
        try:
            deadline = time.monotonic() + 20
            while not writing.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert writing.exists()
            asked = time.monotonic()
            run.send_signal(told)
            time.sleep(0.2)  # a program that ends at once is gone before its git
            for group in process_groups_of(paper):
                os.killpg(group, signal.SIGTERM)
            run.wait(20)
        finally:
            run.kill()
    assert time.monotonic() - asked < 8
    yield


def the_old_commit_is_whole(paper: Path, before: str, suffix: str = ".md") -> None:
    """The files are those of the commit before the pull, and nothing keeps the next pull from it."""
    assert git(paper, "status", "--porcelain") == ""
    assert git(paper, "rev-parse", "HEAD") == before
    assert [(paper / (name + suffix)).read_text(encoding="utf-8") for name in "ab"] == ["old\n", "old\n"]
    assert not (paper / ".git" / "index.lock").exists()


@pytest.mark.skipif(shutil.which("pgrep") is None, reason="pgrep is not installed")
@pytest.mark.parametrize("program", [SERVING, STARTING], ids=["serving", "starting"])
def test_a_stop_while_a_pull_writes_leaves_the_files_of_one_commit(tmp_path, program):
    """systemd ends a unit by telling all its processes at once, the git of a pull too, which then goes with a file
    taken away and another already new. The server puts them back before it ends, also one that does not listen yet, so
    the next one finds every document and no change that would keep it from pulling."""
    paper, writing = behind_its_upstream(tmp_path)
    before = git(paper, "rev-parse", "HEAD")
    options = ["--manuscript", str(paper), "--git-pull", "--doc", "a=A:a.md", "--doc", "b=B:b.md"]
    options += ["--state-dir", str(tmp_path / "state"), "--auth", "local"]
    with stopped_while_writing(paper, writing, [program, *options], signal.SIGTERM):
        the_old_commit_is_whole(paper, before)


@pytest.mark.skipif(shutil.which("pgrep") is None, reason="pgrep is not installed")
@pytest.mark.parametrize("told", [signal.SIGTERM, signal.SIGINT], ids=["stop", "ctrl-c"])
def test_a_signal_waits_for_a_merge_in_the_main_thread(tmp_path, told):
    """A run with one LaTeX document pulls before its first build, in the thread that answers signals: a stop or Ctrl+C
    then must not leave the merge between two commits."""
    paper, writing = behind_its_upstream(tmp_path, ".tex")
    before = git(paper, "rev-parse", "HEAD")
    options = ["--manuscript", str(paper), "--main", "a.tex", "--git-pull", "--state-dir", str(tmp_path / "state")]
    with stopped_while_writing(paper, writing, [SERVING, *options, "--auth", "local", "--tex", "host"], told):
        the_old_commit_is_whole(paper, before, ".tex")
