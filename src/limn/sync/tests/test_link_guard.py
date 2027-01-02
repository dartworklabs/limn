"""A pull of a home's paper takes no commit whose links lead the manuscript out of its repository."""

import os
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import pytest

from limn.platform.git import git
from limn.sync import run
from limn.sync.link_service import Confined, confine, lands_at, leads_astray
from limn.sync.rules import Pulled, PullSkipped
from limn.sync.service import SyncService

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


def paper_of(checkout: Path) -> Confined:
    """The paper of checkout as the server of a home registered it."""
    return confine(checkout / PAPER, (checkout / PAPER, checkout / PAPER / "main.tex"))


ASTRAY = [
    {"a": "../.."},
    {"a": "/etc"},
    {"a/paper": "../../secret"},
    {"a/paper/main.tex": "../../../secret/main.tex"},
    {"a": "b", "b": "c/..", "c": ".."},  # by way of other links
    {"a": "b", "b": "a"},  # in a circle
    {"a": ".git"},
    {"a": ".GIT"},
    {"a": "b/../../x", "b/keep": "y"},
    {"a/paper": "../build/../../secret"},  # through a folder that only this disk has
    {"a/paper/main.tex": "../build/../paper/other.tex", "a/paper/other.tex": "x"},  # or a link of it, leading anywhere
    {"a/paper": "../v2", "a/v2/main.tex": "x"},  # within the repository, but the server opens what it registered
    {"a/paper/main.tex": "../shared.tex", "a/shared.tex": "x"},
]


@pytest.mark.parametrize("links", ASTRAY)
def test_a_commit_that_leads_the_manuscript_away_is_not_taken(
    origin: Path, tmp_path: Path, links: dict[str, str]
) -> None:
    """The checkout stays as it was. A server of its own takes it as before."""
    checkout = tmp_path / "checkout"
    paper = paper_of(checkout)
    (checkout / "a" / "build").mkdir()
    commit = relink(origin, links)
    assert "a/paper/main.tex" in links or leads_astray(git, str(origin), commit, Confined(origin, origin / PAPER))
    refused = run.pull(checkout, main_only=True, git=git, confined=paper)
    assert type(refused) is PullSkipped and refused.reason == "leads_outside"
    assert (checkout / PAPER / "main.tex").read_text(encoding="utf-8") == "one\n"
    assert not (checkout / "a").is_symlink()
    (checkout / "a" / "build").rmdir()
    assert type(run.pull(checkout, main_only=True, git=git)) is Pulled


@pytest.mark.parametrize(
    "links",
    [{"elsewhere": "/etc"}, {"a/figs": "../b"}, {"a/paper/main.tex": "body/../body.tex", "a/paper/body/x": "y"}],
)
def test_links_beside_and_within_the_manuscript_are_taken(origin: Path, tmp_path: Path, links: dict[str, str]) -> None:
    """Only where the manuscript itself leads matters here; a build leaves the other links out."""
    relink(origin, links)
    checkout = tmp_path / "checkout"
    assert type(run.pull(checkout, main_only=True, git=git, confined=paper_of(checkout))) is Pulled


def test_a_paper_that_is_the_whole_repository_may_move_its_folders(origin: Path, tmp_path: Path) -> None:
    """The document's folder is found in another place of the same manuscript."""
    checkout = tmp_path / "checkout"
    relink(origin, {"a": "b", "b/paper/main.tex": "../../c/main.tex", "c/main.tex": "x"})
    whole = confine(checkout, paper_of(checkout).within)
    assert type(run.pull(checkout, main_only=True, git=git, confined=whole)) is Pulled


def test_a_paper_whose_manuscript_is_gone_is_pulled(origin: Path, tmp_path: Path) -> None:
    """A folder that a commit does not have leads nowhere else."""
    shutil.rmtree(origin / "a")
    relink(origin, {"kept": "x"})
    checkout = tmp_path / "checkout"
    assert type(run.pull(checkout, main_only=True, git=git, confined=paper_of(checkout))) is Pulled


def test_a_paper_that_was_led_away_is_pulled_in_its_own_repository(origin: Path, tmp_path: Path) -> None:
    """Somebody pulled the link by hand. The other paper's repository stays where it is, and the commit that takes the
    link away comes in."""
    checkout, other = tmp_path / "checkout", tmp_path / "other"
    paper = paper_of(checkout)
    in_git(tmp_path, "clone", "-q", str(origin), "elsewhere")
    in_git(tmp_path, "clone", "-q", str(tmp_path / "elsewhere"), "other")
    (tmp_path / "elsewhere" / "new.tex").write_text("new", encoding="utf-8")
    in_git(tmp_path / "elsewhere", "add", ".")
    in_git(tmp_path / "elsewhere", "commit", "-q", "-m", "new")
    relink(origin, {"a/paper": "../../other/a/paper"})
    in_git(checkout, "pull", "-q", "--ff-only")
    before = in_git(other, "rev-parse", "HEAD")
    (origin / PAPER).unlink()
    (origin / PAPER).mkdir()
    (origin / PAPER / "main.tex").write_text("two\n", encoding="utf-8")
    in_git(origin, "add", "-A")
    in_git(origin, "commit", "-q", "-m", "fixed")
    assert type(run.pull(checkout / PAPER, main_only=True, git=git, confined=paper)) is Pulled
    assert in_git(other, "rev-parse", "HEAD") == before
    assert (checkout / PAPER / "main.tex").read_text(encoding="utf-8") == "two\n"


def test_what_git_cannot_say_counts_as_astray(origin: Path) -> None:
    """A commit that is not there, and a link whose name is no UTF-8."""
    assert lands_at(git, str(origin), "0" * 40, PAPER) is None
    assert lands_at(git, str(origin), "HEAD", PAPER) == PAPER.parts
    shutil.rmtree(origin / "a")
    os.symlink(b"\xff", bytes(origin / "a"))
    in_git(origin, "add", "-A")
    in_git(origin, "commit", "-q", "-m", "bytes")
    assert lands_at(git, str(origin), "HEAD", PAPER) is None


@pytest.mark.parametrize("how", ["moved", "linked", "emptied"])
def test_no_other_repository_is_pulled_once_the_papers_own_is_gone(origin: Path, tmp_path: Path, how: str) -> None:
    """The clone lay in another repository of its owner, which git would find next, or a link leads to one."""
    in_git(tmp_path, "clone", "-q", str(origin), "outer")
    in_git(tmp_path / "outer", "clone", "-q", str(origin), "mine")
    outer, mine = tmp_path / "outer", tmp_path / "outer" / "mine"
    paper = paper_of(mine)
    (origin / "new.tex").write_text("new", encoding="utf-8")
    in_git(origin, "add", ".")
    in_git(origin, "commit", "-q", "-m", "new")
    if how == "emptied":
        shutil.rmtree(mine / ".git")
    else:
        mine.rename(tmp_path / "away")
        if how == "linked":
            mine.symlink_to(outer)
    gone = run.pull(mine / PAPER, main_only=True, git=git, confined=paper)
    assert type(gone) is PullSkipped and gone.reason == "not_git"
    assert not (outer / "new.tex").exists()


def test_the_long_fetch_asks_the_papers_own_repository_and_no_other(origin: Path, tmp_path: Path) -> None:
    """A fetch in a repository the paper is not in would use the sign-in of whoever owns that one."""
    mine, asked = tmp_path / "checkout", list[Path]()
    context = mock.Mock(confined=paper_of(mine), manuscript=mine / PAPER)
    context.git_until = lambda _stop, _words, folder, *_limits: asked.append(folder) or 0
    answers: list[bool] = []

    def watch(_stop: object, _every: object, _once: object, _stamp: object, ahead: Callable[[], bool]) -> None:
        """One long fetch."""
        answers.append(ahead())

    context.watch.watch = watch
    service = SyncService(lambda: context)
    service.watch(threading.Event())
    mine.rename(tmp_path / "away")
    service.watch(threading.Event())
    mine.symlink_to(origin)
    service.watch(threading.Event())
    mine.unlink()
    (tmp_path / "away").rename(mine)
    shutil.rmtree(mine / ".git")
    service.watch(threading.Event())
    assert (answers, asked) == ([True, False, False, False], [mine])


def test_a_link_that_was_taken_away_here_first_is_no_reason_to_stop(origin: Path, tmp_path: Path) -> None:
    """The remote has the link still, in a commit that the checkout is ahead of."""
    checkout = tmp_path / "checkout"
    paper = paper_of(checkout)
    relink(origin, {"a/paper": "../.."})
    in_git(checkout, "pull", "-q", "--ff-only")
    (checkout / PAPER).unlink()
    (checkout / PAPER).mkdir()
    (checkout / PAPER / "main.tex").write_text("two\n", encoding="utf-8")
    in_git(checkout, "add", "-A")
    in_git(checkout, "commit", "-q", "-m", "fixed here")
    assert type(run.pull(checkout, main_only=True, git=git, confined=paper)) is not PullSkipped
