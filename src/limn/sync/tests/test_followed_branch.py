"""The branch a home's own checkout follows takes main's place in the remote watch, and no other branch is pulled."""

import subprocess
from pathlib import Path

import pytest

from limn.platform.git import git
from limn.sync import run
from limn.sync.rules import MAIN, Followed


def in_git(folder: Path, *args: str) -> None:
    """One git command in folder that must succeed."""
    identity = ["-c", "user.name=alice", "-c", "user.email=alice@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A clone of branch `review` of a repository whose review branch has one commit more by now."""
    origin = tmp_path / "origin"
    origin.mkdir()
    in_git(origin, "init", "-q", "-b", "review")
    (origin / "main.tex").write_text("one\n", encoding="utf-8")
    in_git(origin, "add", ".")
    in_git(origin, "commit", "-q", "-m", "one")
    in_git(tmp_path, "clone", "-q", "--branch", "review", "--single-branch", str(origin), "copy")
    (origin / "main.tex").write_text("two\n", encoding="utf-8")
    in_git(origin, "commit", "-q", "-a", "-m", "two")
    return tmp_path / "copy"


@pytest.mark.parametrize(
    ("followed", "text"),
    [(Followed("refs/heads/review"), "two\n"), (MAIN, "one\n"), (Followed("refs/heads/rev"), "one\n")],
)
def test_only_the_followed_branch_is_pulled(checkout: Path, followed: Followed, text: str) -> None:
    """The branch the home names is fast-forwarded; a server of its own leaves a checkout of anything but main alone."""
    run.pull(checkout, main_only=True, git=git, followed=followed)
    assert (checkout / "main.tex").read_text(encoding="utf-8") == text
