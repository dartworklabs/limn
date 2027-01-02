"""The sealed build copy: what a manuscript of a server that holds many papers may bring into its build.

A manuscript is code to LaTeX. Its copy is all its build sees, so the copy holds the files of the manuscript alone: no
repository (whose config can hold a token), and nothing a link leads to outside the manuscript. Every case runs with an
rsync on PATH and without one.

Run: uv run pytest -q src/limn/builds/tests/test_sealed_copy.py
"""

import os
import shutil
import socket
import stat
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from limn.builds import manuscript_copy_service as service, sealed_copy_service as sealed
from limn.builds.manuscript_copy_service import ManuscriptCopyError, copy_manuscript
from limn.platform import files

SECRET = "a token of another paper"


@dataclass(frozen=True)
class Desk:
    """A machine with a paper, its build folder, its state folder and what the paper must not reach."""

    src: Path
    dest: Path
    state: Path
    other: Path

    def copy(self, keep: tuple[str, ...] = ()) -> None:
        """Take the sealed copy."""
        copy_manuscript(self.src, self.dest, self.state, keep, sealed=True)

    def write(self, name: str, text: str = "") -> Path:
        """A file of the paper."""
        path = self.src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text or name, encoding="utf-8")
        return path

    def link(self, name: str, target: str | Path) -> None:
        """A link of the paper."""
        (self.src / name).parent.mkdir(parents=True, exist_ok=True)
        (self.src / name).symlink_to(target)

    def holds(self) -> set[str]:
        """Every name in the copy, folders and links too, without following a link."""
        return {
            os.path.relpath(os.path.join(at, name), self.dest)
            for at, folders, files in os.walk(self.dest)
            for name in (*folders, *files)
        }

    def reaches(self) -> str:
        """All that a reader of the copy gets to read: its files, and what its links lead to outside it."""
        texts = []
        for path in (self.dest / name for name in self.holds()):
            if path.is_file():
                texts.append(path.read_text())
            elif path.is_symlink() and not path.resolve().is_relative_to(self.dest):
                texts += [file.read_text() for file in path.resolve().rglob("*") if file.is_file()]
        return "\n".join(texts)


@pytest.fixture(params=["rsync", "no rsync"])
def desk(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    """A paper of two files beside another paper that holds SECRET, on a machine with and without rsync."""
    if request.param == "no rsync":
        monkeypatch.setattr(shutil, "which", lambda name: None)
    elif shutil.which("rsync") is None:
        pytest.skip("rsync is not installed")
    root = tmp_path.resolve()
    made = Desk(root / "papers" / "one", root / "state" / "build", root / "state", root / "papers" / "two")
    for folder in (made.src, made.dest, made.other / "figs"):
        folder.mkdir(parents=True)
    for name in ("main.tex", "figs/secret.tex"):
        (made.other / name).write_text(SECRET, encoding="utf-8")
    made.write("main.tex")
    made.write("parts/one.tex")
    return made


PAPER = {"main.tex", "parts", "parts/one.tex"}


def test_the_copy_holds_the_files_of_the_paper(desk: Desk):
    """Content, run permission and times come along: latexmk judges by them what to run again."""
    script = desk.write("bin/plot.sh", "#!/bin/sh\n")
    script.chmod(0o755)
    os.utime(script, ns=(10**18, 10**18 + 7))
    desk.copy()
    assert desk.holds() == PAPER | {"bin", "bin/plot.sh"}
    assert (desk.dest / "parts/one.tex").read_text() == "parts/one.tex"
    assert (desk.dest / "bin/plot.sh").stat().st_mode & 0o777 == 0o755
    assert (desk.dest / "bin/plot.sh").stat().st_mtime_ns == 10**18 + 7


@pytest.mark.parametrize("name", [".git", "parts/.git", "lib/deep/.git", ".GIT"])
def test_no_repository_comes_along(desk: Desk, name: str):
    """A .git folder, one of a submodule deeper down, and a name a disk that ignores letter case opens it by."""
    desk.write(name + "/config", "url = https://x-access-token:%s@example.com" % SECRET)
    desk.copy()
    assert SECRET not in desk.reaches()
    assert not {held for held in desk.holds() if ".git" in held.lower()}


def test_the_file_and_the_link_that_stand_for_a_repository_stay_behind(desk: Desk):
    """A worktree and a submodule have a file .git that names the folder; a link may have the name as well."""
    desk.write(".git", "gitdir: /somewhere")
    desk.link("parts/.git", "one.tex")
    desk.copy()
    assert desk.holds() == PAPER


def test_a_link_to_the_repository_stays_behind(desk: Desk):
    """The link lies in the paper and leads to a place in it, but the copy has nothing there."""
    desk.write(".git/config", SECRET)
    desk.link("settings", ".git/config")
    desk.link("parts/all", "../.git")
    desk.copy()
    assert desk.holds() == PAPER


def test_a_repository_of_an_earlier_copy_goes(desk: Desk):
    """The build folder of a server that was not sealed before has a .git and links that the sealed copy takes out."""
    (desk.dest / ".git").mkdir()
    (desk.dest / ".git" / "config").write_text(SECRET)
    (desk.dest / "out").symlink_to(desk.other)
    (desk.dest / "parts").symlink_to(desk.other)
    desk.copy()
    assert desk.holds() == PAPER
    assert (desk.other / "main.tex").read_text() == SECRET


WAYS_OUT = {
    "file": {"a.tex": "OTHER/main.tex"},
    "relative file": {"a.tex": "../two/main.tex"},
    "folder": {"figs": "OTHER"},
    "relative folder": {"figs": "../two"},
    "chain": {"a.tex": "b.tex", "b.tex": "parts/c.tex", "parts/c.tex": "OTHER/main.tex"},
    "chain through a folder": {"way": "parts/up", "parts/up": "../../two"},
    "in a linked folder": {"same": "parts", "parts/a.tex": "OTHER/main.tex"},
    "out and back by name": {"up": "..", "a.tex": "up/two/main.tex"},
    "the folder above": {"up": ".."},
    "a name that begins alike": {"a.tex": "../one-more/main.tex"},
}


@pytest.mark.parametrize("way", WAYS_OUT)
def test_a_link_out_of_the_paper_brings_nothing(desk: Desk, way: str):
    """Nothing of the other paper is read through the copy, and no link in it leads out of it."""
    shutil.copytree(desk.other, desk.src.with_name("one-more"))
    for name, target in WAYS_OUT[way].items():
        desk.link(name, target.replace("OTHER", str(desk.other)))
    desk.copy()
    assert SECRET not in desk.reaches()
    for name in desk.holds():
        assert (desk.dest / name).resolve().is_relative_to(desk.dest), name
    assert (desk.dest / "parts/one.tex").read_text() == "parts/one.tex"


@pytest.mark.parametrize(
    ("name", "target"),
    [("alias.tex", "parts/one.tex"), ("parts/up.tex", "../main.tex"), ("same", "parts"), ("parts/loop", "../parts")],
)
def test_a_link_inside_the_paper_goes_on_working(desk: Desk, name: str, target: str):
    """It stays a link, so a file read by two names is one file in the copy as well."""
    desk.link(name, target)
    desk.copy()
    assert (desk.dest / name).is_symlink()
    there = (desk.dest / name).resolve(strict=True).relative_to(desk.dest)
    assert there == (desk.src / name).resolve().relative_to(desk.src)


def test_a_chain_and_an_absolute_link_inside_the_paper_lead_to_the_same_place_in_the_copy(desk: Desk):
    """The build sees no folder but the copy, so a link that names the paper's own folder in full is written anew."""
    desk.link("a.tex", desk.src / "parts" / "b.tex")
    desk.link("parts/b.tex", "one.tex")
    desk.copy()
    for name in ("a.tex", "parts/b.tex"):
        assert (desk.dest / name).resolve(strict=True) == desk.dest / "parts" / "one.tex"


def test_a_link_that_leads_nowhere_or_to_itself_stays_behind(desk: Desk):
    """The paper builds without it, and says itself when it needs the file."""
    desk.link("gone.tex", "nowhere.tex")
    desk.link("round.tex", "round.tex")
    desk.copy()
    assert desk.holds() == PAPER


def test_what_every_copy_leaves_out_stays_behind(desk: Desk):
    """The folders and files the ordinary copy skips, and a link to one of them."""
    for name in ("diff/old.tex", "parts/diff_temporary/old.tex", "main.synctex.gz"):
        desk.write(name)
    desk.link("old.tex", "diff/old.tex")
    desk.link("old.gz", "main.synctex.gz")
    desk.copy()
    assert desk.holds() == PAPER


@pytest.mark.parametrize("name", ["limn-state", "parts/st[a]te*"])
def test_a_state_folder_in_the_paper_stays_behind(desk: Desk, name: str):
    """It holds token hashes and the build folder itself, and a link may lead into it."""
    state = desk.src / name
    (state / "build").mkdir(parents=True)
    (state / "tokens.json").write_text(SECRET)
    desk.link("t.json", state / "tokens.json")
    desk.link("all", state)
    inside = Desk(desk.src, state / "build", state, desk.other)
    for _ in range(2):
        inside.copy()
        assert inside.holds() == PAPER


def test_a_socket_and_a_pipe_stay_behind(desk: Desk, monkeypatch: pytest.MonkeyPatch):
    """Opening a pipe that nobody writes to would hold the build for good."""
    os.mkfifo(desk.src / "pipe.tex")
    monkeypatch.chdir(desk.src)  # the address of a socket is short
    with socket.socket(socket.AF_UNIX) as listening:
        listening.bind("door")
        desk.copy()
    assert desk.holds() == PAPER


def test_the_kept_files_are_neither_removed_nor_overwritten(desk: Desk):
    """The byproducts of the last build stay, a committed file of the same name does not land on them, and all else that
    the build left goes."""
    for name in ("main.aux", "parts/one.aux", "left.log", "old/left.aux"):
        (desk.dest / name).parent.mkdir(exist_ok=True)
        (desk.dest / name).write_text("the build's")
    desk.write("main.aux", "committed")
    desk.copy(("main.aux", "parts/one.aux", "old/not-there.aux"))
    assert desk.holds() == PAPER | {"main.aux", "parts/one.aux"}
    assert {(desk.dest / name).read_text() for name in ("main.aux", "parts/one.aux")} == {"the build's"}


def test_a_kept_name_that_the_build_made_a_link_is_not_kept(desk: Desk):
    """The manuscript's own code may have put a link in the place of a byproduct that the server reads later."""
    (desk.dest / "main.aux").symlink_to(desk.other / "main.tex")
    (desk.dest / "parts").symlink_to(desk.other)
    (desk.other / "one.aux").write_text(SECRET)
    desk.copy(("main.aux", "parts/one.aux"))
    assert desk.holds() == PAPER
    assert (desk.other / "one.aux").read_text() == SECRET


def test_a_read_only_paper_is_copied_again_and_again(desk: Desk):
    """The copy is this account's to write, whatever the modes of the paper."""
    desk.src.joinpath("main.tex").chmod(0o444)
    for folder in (desk.src / "parts", desk.src):
        folder.chmod(0o555)
    try:
        for _ in range(2):
            desk.copy()
            (desk.dest / "parts" / "one.aux").write_text("written by the build")
            (desk.dest / "main.tex").write_text("written by the build")
        desk.copy()
    finally:
        for folder in (desk.src, desk.src / "parts"):
            folder.chmod(0o755)
    assert desk.holds() == PAPER


def test_a_name_that_is_not_text_is_copied(desk: Desk):
    """A name may hold any bytes."""
    try:
        (desk.src / os.fsdecode(b"\xff.tex")).write_text("odd")
    except OSError:
        pytest.skip("the file system takes no such name")
    desk.copy()
    assert (desk.dest / os.fsdecode(b"\xff.tex")).read_text() == "odd"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_file_that_cannot_be_read_stops_the_build(desk: Desk):
    """A copy without it would show a paper that nobody wrote."""
    desk.write("closed.tex").chmod(0)
    with pytest.raises(ManuscriptCopyError, match="closed.tex"):
        desk.copy()


def test_a_copy_past_its_time_says_the_limit_and_what_to_do(desk: Desk, monkeypatch: pytest.MonkeyPatch):
    """As the ordinary copy does."""
    monkeypatch.setattr(service, "COPY_TIMEOUT_S", -1)
    with pytest.raises(ManuscriptCopyError, match="원고 폴더 밖으로"):
        desk.copy()


def test_folders_nested_without_end_stop_the_copy(desk: Desk):
    """Each level holds two open folders, and the server has a limited number of those for all its papers."""
    desk.write("/".join("d" * (sealed.DEPTH_MAX + 1)) + "/a.tex")
    with pytest.raises(ManuscriptCopyError, match="deep"):
        desk.copy()


def swapping(desk: Desk, name: str, target: Path) -> Callable[[], None]:
    """What puts a link to target in the place of `name` and the real thing back, over and over, until called."""
    real, link, stop = desk.src / name, desk.src.parent / "link", threading.Event()
    aside = desk.src.parent / "aside"
    link.symlink_to(target)

    def swap() -> None:
        """Change the two as fast as it goes."""
        while not stop.is_set():
            os.rename(real, aside)
            os.rename(link, real)
            os.rename(real, link)
            os.rename(aside, real)

    thread = threading.Thread(target=swap)
    thread.start()

    def end() -> None:
        """Stop, with the real thing in its place."""
        stop.set()
        thread.join()

    return end


def test_a_link_that_became_a_file_again_is_copied_as_the_file(desk: Desk, monkeypatch: pytest.MonkeyPatch):
    """It was listed as a link, and then led to itself: the copy would have held a link to its own name."""
    (desk.src / "main.tex").rename(desk.src / "aside.tex")
    desk.link("main.tex", "aside.tex")
    real = os.path.realpath

    def late(path: str | Path, **how: bool) -> str:
        """The place a path leads to, after the link of main.tex gave way to the file."""
        if Path(path) == desk.src / "main.tex" and (desk.src / "main.tex").is_symlink():
            (desk.src / "aside.tex").replace(desk.src / "main.tex")
        return real(path, **how)

    monkeypatch.setattr(os.path, "realpath", late)
    desk.copy()
    assert not (desk.dest / "main.tex").is_symlink()
    assert (desk.dest / "main.tex").read_text() == (desk.src / "main.tex").read_text()


@pytest.mark.parametrize("name", ["main.tex", "parts"])
def test_a_file_or_folder_swapped_for_a_link_while_it_is_copied_brings_nothing(desk: Desk, name: str):
    """What is read is what was checked: a link put in the place between the two is refused, never followed."""
    end = swapping(desk, name, desk.other / "main.tex" if name == "main.tex" else desk.other)
    try:
        for _ in range(60):
            try:
                desk.copy()
            except ManuscriptCopyError as refused:
                assert "vanishing" in str(refused)
            assert SECRET not in desk.reaches()
    finally:
        end()


def test_the_folder_of_a_settled_paper_swapped_for_a_link_while_it_is_copied_brings_nothing(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
):
    """A pull may put a link to another paper in the place of the paper's own folder, just before the copy opens it."""
    monkeypatch.setattr(files, "_held_roots", {desk.src})
    desk.src.rename(desk.src.parent / "aside")
    desk.src.symlink_to(desk.other)
    with pytest.raises(ManuscriptCopyError):
        desk.copy()
    assert SECRET not in desk.reaches()
    desk.src.unlink()
    (desk.src.parent / "aside").rename(desk.src)
    desk.copy()
    assert desk.holds() == PAPER


def test_a_folder_of_a_settled_paper_that_moved_within_it_is_copied_from_there(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
):
    """An author may move the build folder and leave a link. One into the repository's own folder leads to keys."""
    monkeypatch.setattr(files, "_held_roots", {desk.src})
    desk.write(".git/config", SECRET)
    (desk.src / "tex").symlink_to("parts")
    copy_manuscript(desk.src / "tex", desk.dest, desk.state, sealed=True)
    assert desk.holds() == {"one.tex"}
    for target in (".git", "../two", "tex"):
        (desk.src / "tex").unlink()
        (desk.src / "tex").symlink_to(target)
        with pytest.raises(ManuscriptCopyError):
            copy_manuscript(desk.src / "tex", desk.dest, desk.state, sealed=True)
        assert SECRET not in desk.reaches()


def test_a_file_saved_while_it_is_copied_is_copied_as_it_was_saved(desk: Desk, monkeypatch: pytest.MonkeyPatch):
    """An editor puts a new file in the place of the listed one: the copy is made again and has it."""
    real, passes = sealed.sealed_copy, []

    def saving(*args: object, **options: object) -> list[str]:
        """The first pass says a file was gone when its turn came."""
        passes.append(real(*args, **options))
        if len(passes) == 1:
            desk.write("main.tex", "saved")
            return ["main.tex"]
        return passes[-1]

    monkeypatch.setattr(service, "sealed_copy", saving)
    desk.copy()
    assert (desk.dest / "main.tex").read_text() == "saved"


NAMES = st.sampled_from(["a", "b", "c", ".git", "diff"])
PLACES = st.lists(NAMES, min_size=1, max_size=3).map("/".join)
TARGETS = st.one_of(PLACES, PLACES.map("../".__add__), PLACES.map("../../".__add__), st.just(".."), st.just("OTHER"))


@settings(max_examples=150, suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None)
@given(files=st.lists(PLACES, max_size=5), links=st.lists(st.tuples(PLACES, TARGETS), max_size=6))
def test_no_arrangement_of_links_leads_out_of_the_copy(tmp_path_factory, files, links):
    """Whatever a paper links to what, each name in the copy resolves to a place in it, no repository is there, and a
    file the paper itself holds outside such folders is there with its content."""
    root = tmp_path_factory.mktemp("links").resolve()
    desk = Desk(root / "one", root / "state" / "build", root / "state", root / "two")
    for folder in (desk.src, desk.dest, desk.other):
        folder.mkdir(parents=True)
    (desk.other / "a").write_text(SECRET)
    for name in files:
        try:
            desk.write(name)
        except OSError:  # a file stands where this one needs a folder, or the other way around
            continue
    for name, target in links:
        try:
            desk.link(name, desk.other if target == "OTHER" else target)
        except OSError:
            continue
    desk.copy()
    assert SECRET not in desk.reaches()
    for name in desk.holds():
        assert (desk.dest / name).resolve(strict=True).is_relative_to(desk.dest)
        assert ".git" not in name
    for name in files:
        path = desk.src / name
        plain = path.resolve() == path and path.is_file() and not {".git"} & set(path.parts)
        if plain and "diff" not in Path(name).parts[:-1]:
            assert stat.S_ISREG((desk.dest / name).lstat().st_mode)
            assert (desk.dest / name).read_text() == name
