"""What a folder of this machine is a clone of."""

import os
import subprocess
from pathlib import Path

import pytest

from limn.home.clones_service import GOOD_FOR, Clones, named_in, repositories_at


def clone(folder: Path, *remotes: str) -> Path:
    """A repository with these remotes."""
    subprocess.run(["git", "init", "-q", folder], check=True)
    for number, remote in enumerate(remotes):
        subprocess.run(["git", "-C", folder, "remote", "add", "r%d" % number, remote], check=True)
    return folder


@pytest.mark.parametrize(
    "address",
    [
        "git@github.com:Example/Heat.git", "https://github.com/example/heat", "https://github.com/example/heat.git/",
        "ssh://git@ssh.github.com:443/example/heat.git", "work:example/heat", "https://user:x@github.com/example/heat",
    ],
)  # fmt: skip
def test_an_address_names_its_repository_however_it_is_written(address: str) -> None:
    """Case, ending, port and the name of the machine do not matter."""
    assert named_in(address) == "example/heat"


def test_a_folder_has_the_repositories_of_the_clone_around_it(tmp_path: Path) -> None:
    """Of each remote, and nothing where there is no clone or no remote."""
    made = clone(tmp_path / "a", "git@github.com:example/heat.git", "https://github.com/example/fork")
    (made / "paper").mkdir()
    assert repositories_at(made / "paper") == {"example/heat", "example/fork"}
    assert repositories_at(clone(tmp_path / "b")) == frozenset()
    (tmp_path / ".git").mkdir()  # an empty one is no clone
    assert repositories_at(tmp_path) == frozenset()


def test_clones_of_clones_are_followed_and_a_circle_ends(tmp_path: Path) -> None:
    """Also over an address below the folder, and through a bare repository."""
    bare = tmp_path / "bare"
    subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
    subprocess.run(["git", "-C", bare, "remote", "add", "up", "https://github.com/example/heat"], check=True)
    one = clone(tmp_path / "one", "../bare", str(tmp_path / "two"), str(tmp_path / "gone"))
    two = clone(tmp_path / "two", "file://%s" % one)
    found = repositories_at(two)
    assert found is not None and "example/heat" in found


def test_a_clone_that_git_cannot_read_is_told_from_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings that are broken, a folder that is shut, and settings that never end."""
    broken = clone(tmp_path / "broken")
    (broken / ".git" / "config").write_text("[remote")
    assert repositories_at(broken) is None
    shut = clone(tmp_path / "shut")
    (shut / ".git").chmod(0)
    try:
        assert repositories_at(shut) is None
    finally:
        (shut / ".git").chmod(0o700)
    monkeypatch.setattr("limn.home.clones_service.PATIENCE", 0.3)
    hangs = clone(tmp_path / "hangs")
    os.mkfifo(hangs / "pipe")
    with (hangs / ".git" / "config").open("a") as config:
        config.write("[include]\n\tpath = %s\n" % (hangs / "pipe"))
    assert repositories_at(hangs) is None


def test_a_clone_of_another_account_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """git passes over one that it finds by itself (its own test switch says so here)."""
    made = clone(tmp_path / "theirs", "https://github.com/example/heat")
    monkeypatch.setattr("limn.platform.git.KEPT_GIT_VARS", {"GIT_TEST_ASSUME_DIFFERENT_OWNER"})
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    assert repositories_at(made) == {"example/heat"}


def test_an_answer_is_remembered_from_when_it_came(tmp_path: Path) -> None:
    """A slow one is not asked for again at once."""
    clock, asked = [0.0], list[Path]()

    def look(folder: Path) -> None:
        """Take longer than an answer holds."""
        asked.append(folder)
        clock[0] += GOOD_FOR + 1

    clones = Clones(look, lambda: clock[0])
    assert (clones.at(tmp_path), clones.at(tmp_path), len(asked)) == (None, None, 1)
    clock[0] += GOOD_FOR
    clones.at(tmp_path)
    assert len(asked) == 2
