"""A pull of a home's paper takes no commit whose links lead the manuscript out of its repository."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from limn.platform.git import git
from limn.sync import run
from limn.sync.link_service import leads_outside
from limn.sync.rules import Pulled, PullSkipped

PAPER = Path("a/paper")


def in_git(folder: Path, *args: str) -> str:
    """What one git command in folder says, which must succeed."""
    identity = ["-c", "user.name=alice", "-c", "user.email=alice@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(
        ["git", *identity, *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """A repository with a manuscript two folders down, which checkout is a clone of."""
    made = tmp_path / "origin"
    (made / PAPER).mkdir(parents=True)
    (made / PAPER / "main.tex").write_text("one\n", encoding="utf-8")
    in_git(made, "init", "-q", "-b", "main")
    in_git(made, "add", ".")
    in_git(made, "commit", "-q", "-m", "one")
    in_git(tmp_path, "clone", "-q", str(made), "checkout")
    return made


def relink(origin: Path, links: dict[str, str]) -> str:
    """Commit these links in the place of what was there; the commit."""
    for name, target in links.items():
        place = origin / name
        if place.is_dir() and not place.is_symlink():
            shutil.rmtree(place)
        place.unlink(missing_ok=True)
        place.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, place)
    in_git(origin, "add", "-A")
    in_git(origin, "commit", "-q", "-m", "links")
    return in_git(origin, "rev-parse", "HEAD")


OUTSIDE = [
    {"a": "../.."},
    {"a": "/etc"},
    {"a/paper": "../../secret"},
    {"a/paper/main.tex": "../../../secret/main.tex"},
    {"a": "b", "b": "c/..", "c": ".."},  # by way of other links
    {"a": "b", "b": "a"},  # in a circle
    {"a": ".git"},
    {"a": ".GIT"},
    {"a": "b/../../x", "b/keep": "y"},
]


@pytest.mark.parametrize("links", OUTSIDE)
def test_a_commit_that_leads_the_manuscript_away_is_not_taken(
    origin: Path, tmp_path: Path, links: dict[str, str]
) -> None:
    """The checkout stays as it was. A server of its own takes it as before."""
    checkout = tmp_path / "checkout"
    confined = (checkout, checkout / PAPER, checkout / PAPER / "main.tex")
    relink(origin, links)
    refused = run.pull(checkout, main_only=True, git=git, confined=confined)
    assert type(refused) is PullSkipped and refused.reason == "leads_outside"
    assert (checkout / PAPER / "main.tex").read_text(encoding="utf-8") == "one\n"
    assert not (checkout / "a").is_symlink()
    assert type(run.pull(checkout, main_only=True, git=git)) is Pulled


@pytest.mark.parametrize(
    "links",
    [{"a": "b", "b/paper/main.tex": "../../c/main.tex", "c/main.tex": "x"}, {"elsewhere": "/etc"}, {"a/figs": "../b"}],
)
def test_links_inside_the_repository_and_beside_the_manuscript_are_taken(
    origin: Path, tmp_path: Path, links: dict[str, str]
) -> None:
    """Only where the manuscript itself leads matters here; a build leaves the other links out."""
    checkout = tmp_path / "checkout"
    relink(origin, links)
    taken = run.pull(checkout, main_only=True, git=git, confined=(checkout / PAPER, checkout / PAPER / "main.tex"))
    assert type(taken) is Pulled


def test_what_git_cannot_say_counts_as_outside(origin: Path) -> None:
    """A commit that is not there, and a link whose name is no UTF-8."""
    assert leads_outside(git, str(origin), "0" * 40, PAPER)
    shutil.rmtree(origin / "a")
    os.symlink(b"\xff", bytes(origin / "a"))
    in_git(origin, "add", "-A")
    in_git(origin, "commit", "-q", "-m", "bytes")
    assert leads_outside(git, str(origin), "HEAD", PAPER)
