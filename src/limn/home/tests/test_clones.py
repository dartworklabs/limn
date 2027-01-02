"""What a folder of this machine is a clone of."""

import os
import subprocess
from pathlib import Path

import pytest

from limn.home.clones_service import CLONES_MOST, GOOD_FOR, Clones, named_in, repositories_at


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


def test_an_address_without_its_ending_is_found(tmp_path: Path) -> None:
    """git finds paper.git by the name paper."""
    clone(tmp_path / "paper.git", "https://github.com/example/heat")
    found = repositories_at(clone(tmp_path / "copy", str(tmp_path / "paper")))
    assert found is not None and "example/heat" in found


def test_a_file_address_is_read_as_git_reads_it(tmp_path: Path) -> None:
    """With its signs written as numbers; a plain path is taken as it stands."""
    clone(tmp_path / "my paper", "https://github.com/example/heat")
    clone(tmp_path / "my%20paper", "https://github.com/example/other")
    by_address = repositories_at(clone(tmp_path / "one", "file://%s/my%%20paper" % tmp_path))
    by_path = repositories_at(clone(tmp_path / "two", "%s/my%%20paper" % tmp_path))
    assert by_address is not None and "example/heat" in by_address and "example/other" not in by_address
    assert by_path is not None and "example/other" in by_path and "example/heat" not in by_path
    assert repositories_at(clone(tmp_path / "three", "file://%s/my%%00paper" % tmp_path)) is None


def test_more_clones_than_are_followed_and_links_in_a_circle_are_told_from_none(tmp_path: Path) -> None:
    """Whose files they are is then not known."""
    last = clone(tmp_path / "0", "https://github.com/example/heat")
    for number in range(1, CLONES_MOST + 1):
        last = clone(tmp_path / str(number), str(last))
        found = repositories_at(last)
        assert (found is not None and "example/heat" in found) == (number < CLONES_MOST), number
    for name, other in (("x", "y"), ("y", "x")):
        (tmp_path / name).symlink_to(tmp_path / other)
    circle = repositories_at(clone(tmp_path / "circle", str(tmp_path / "x")))
    assert circle is None or "example/heat" not in circle  # a RuntimeError before Python 3.13; later it leads nowhere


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
    """A slow one is not asked for again at once, and the log has it once while nothing changes."""
    clock, asked, said = [0.0], list[Path](), list[str]()

    def look(folder: Path) -> None:
        """Take longer than an answer holds."""
        asked.append(folder)
        clock[0] += GOOD_FOR + 1

    clones = Clones(look, lambda: clock[0], said.append)
    assert (clones.at(tmp_path), clones.at(tmp_path), len(asked)) == (None, None, 1)
    clock[0] += GOOD_FOR
    clones.at(tmp_path)
    assert (len(asked), len(said)) == (2, 1)
    assert str(tmp_path) in said[0]
