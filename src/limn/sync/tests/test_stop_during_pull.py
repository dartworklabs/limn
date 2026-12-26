"""A server told to stop while git writes a pulled commit's files leaves the manuscript whole.

Run: uv run pytest -q src/limn/sync/tests/test_stop_during_pull.py
"""

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from limn.platform.git import git_env

SRC = Path(__file__).resolve().parents[3]
IDENTITY = ("-c", "user.name=Alice", "-c", "user.email=alice@example.com")


def git(cwd: Path, *args: str) -> str:
    """What `git <args>` in cwd prints; it must succeed."""
    done = subprocess.run(["git", *IDENTITY, *args], cwd=cwd, env=git_env(), capture_output=True, text=True, check=True)
    return done.stdout.strip()


def behind_its_upstream(tmp_path: Path) -> tuple[Path, Path]:
    """A manuscript whose upstream has one commit more, and the file that appears once git writes that commit's b.md:
    a filter, as Git LFS has one, takes half a minute the first time, when a.md is already the new one."""
    paper, other, writing = tmp_path / "paper", tmp_path / "other", tmp_path / "writing"
    paper.mkdir()
    git(paper, "init", "-q", "-b", "main")
    (paper / ".gitattributes").write_text("b.md filter=slow\n", encoding="utf-8")
    for name in ("a.md", "b.md"):
        (paper / name).write_text("old\n", encoding="utf-8")
    git(paper, "add", "-A")
    git(paper, "commit", "-qm", "first")
    git(tmp_path, "clone", "-q", "--bare", "paper", "up.git")
    git(tmp_path, "clone", "-q", "up.git", "other")
    for name in ("a.md", "b.md"):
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


@pytest.mark.skipif(shutil.which("pgrep") is None, reason="pgrep is not installed")
def test_a_stop_while_a_pull_writes_leaves_the_files_of_one_commit(tmp_path):
    """systemd ends a unit by telling all its processes at once, the git of a pull too, which then goes with a file
    taken away and another already new. The server puts them back before it ends, so the next one finds every document
    and no change that would keep it from pulling."""
    paper, writing = behind_its_upstream(tmp_path)
    before = git(paper, "rev-parse", "HEAD")
    kept = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_", "GIT_"))}
    with subprocess.Popen(
        [sys.executable, "-c", "from limn.server import main; main()", "--manuscript", str(paper), "--git-pull"]
        + ["--doc", "a=A:a.md", "--doc", "b=B:b.md", "--state-dir", str(tmp_path / "state"), "--auth", "local"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=kept | {"HOME": str(tmp_path), "PYTHONPATH": str(SRC)},
    ) as run:
        try:
            deadline = time.monotonic() + 20
            while not writing.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert writing.exists()
            asked = time.monotonic()
            run.send_signal(signal.SIGTERM)
            for group in process_groups_of(paper):
                os.killpg(group, signal.SIGTERM)
            run.wait(20)
        finally:
            run.kill()
    assert time.monotonic() - asked < 8
    assert git(paper, "status", "--porcelain") == ""
    assert git(paper, "rev-parse", "HEAD") == before
    assert [(paper / name).read_text(encoding="utf-8") for name in ("a.md", "b.md")] == ["old\n", "old\n"]
