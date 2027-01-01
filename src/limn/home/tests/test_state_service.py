"""The folders of a paper after the home, or the machine, ended in the middle of a change: nothing that was moved aside
stays lost."""

from pathlib import Path

import pytest

from limn.home.contracts import CannotDo, Stopped
from limn.home.launch_service import Folders
from limn.home.state_service import Copier, highest_number, mend, put_state, replace_checkout
from limn.home.values import PaperId, Words

HEAT = PaperId("heat")


@pytest.fixture
def folders(tmp_path: Path) -> Folders:
    """The folders of a home with one paper."""
    made = Folders(tmp_path / "data", tmp_path / "run")
    made.paper(HEAT).mkdir(parents=True)
    return made


def filled(folder: Path, seq: str) -> Path:
    """A folder with a pin number in it."""
    folder.mkdir(parents=True)
    (folder / "pins.seq").write_text(seq)
    return folder


def test_a_state_that_was_moved_aside_comes_back(folders: Folders) -> None:
    """The latest of those that were put aside, by the order they were."""
    for name, seq in (("20270101-090000", "1"), ("20270102-090000-2", "3"), ("20270102-090000", "2")):
        filled(folders.paper(HEAT) / ("state.before-" + name), seq)
    assert mend(folders, HEAT) == (folders.state(HEAT),)
    assert (folders.state(HEAT) / "pins.seq").read_text() == "3"
    assert mend(folders, HEAT) == ()
    assert len(list(folders.paper(HEAT).glob("state.before-*"))) == 2


def test_a_repository_that_was_moved_aside_comes_back(folders: Folders) -> None:
    """Only when nothing took its place."""
    old = filled(folders.paper(HEAT) / "checkout.old", "1")
    assert mend(folders, HEAT) == (folders.checkout(HEAT),)
    filled(old, "2")
    assert mend(folders, HEAT) == ()
    assert (folders.checkout(HEAT) / "pins.seq").read_text() == "1"


def test_what_cannot_take_the_place_leaves_it_as_it_was(folders: Folders, monkeypatch: pytest.MonkeyPatch) -> None:
    """A full disk or a folder that is gone: the pins and the repository that were there are there again."""
    state, checkout = filled(folders.state(HEAT), "5"), filled(folders.checkout(HEAT), "6")
    fresh = filled(folders.data / "fresh", "1")
    rename = Path.rename

    def failing(self: Path, target: Path) -> Path:
        """Everything is moved but the new one."""
        if self == fresh:
            raise OSError("no room")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", failing)
    with pytest.raises(OSError, match="no room"):
        put_state(folders, HEAT, fresh, "20270101-090000")
    with pytest.raises(OSError, match="no room"):
        replace_checkout(folders, HEAT, fresh)
    assert ((state / "pins.seq").read_text(), (checkout / "pins.seq").read_text()) == ("5", "6")
    assert not list(folders.paper(HEAT).glob("state.before-*")) and not (folders.paper(HEAT) / "checkout.old").exists()


def test_the_highest_number_counts_every_folder(folders: Folders) -> None:
    """A file that holds no number is no zero, or a number would be given twice: the pins there tell it."""
    filled(folders.state(HEAT), "5")
    aside = filled(folders.paper(HEAT) / "state.before-20270101-090000", "9")
    assert highest_number(folders, HEAT, folders.data / "none") == 9
    for lost in ("nine", "", "\udcff"):
        (aside / "pins.seq").write_text(lost, errors="surrogateescape")
        (aside / "pins.jsonl").write_text('{"id": 3}\nno pin\n{"id": 11}\n')
        (aside / "pins.dropped.jsonl").write_text('{"id": 12}\n{"id": "x"}\n')
        assert highest_number(folders, HEAT, folders.data / "none") == 12


def test_a_copy_that_was_begun_is_begun_anew(folders: Folders) -> None:
    """What a server that died left of its copy is no reason to fail for twenty minutes."""
    filled(folders.state(HEAT), "5")
    half = filled(folders.data / "copy", "1")
    (half / "pins.jsonl").write_text('{"id"')
    copier = Copier(folders, lambda _paper: Stopped(Words("")), "key", patience=0, ended=lambda _wait: True)
    answer = copier(HEAT, half)
    assert not isinstance(answer, CannotDo), answer
    assert [(path.name, path.read_text()) for path in half.iterdir()] == [("pins.seq", "5")]
