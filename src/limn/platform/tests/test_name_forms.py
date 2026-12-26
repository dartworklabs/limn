"""One file under two spellings of its name (limn.platform.files, limn.platform.text).

Unicode writes an accented letter or a Hangul syllable composed (NFC, as git and Linux programs do) or taken apart (NFD,
as macOS hands names out). On a disk that compares bytes the other spelling opens nothing. The tree rule therefore gives
a path the names the folders list, so one file has one name everywhere; two files that differ only that way stay two.

Run: uv run pytest -q src/limn/platform/tests/test_name_forms.py
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from limn.platform.files import BadPath, ManuscriptFile, NotAFile, OutsideTree, file_in_tree, listed_path, tree_part
from limn.platform.text import name_among, same_name

from helpers_folder_names import two_spellings

NFC = unicodedata.normalize("NFC", "그림é")
NFD = unicodedata.normalize("NFD", NFC)


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    """A manuscript root and a state folder beside it, both empty and resolved."""
    root, state = tmp_path.resolve() / "ms", tmp_path.resolve() / "state"
    root.mkdir()
    state.mkdir()
    return root, state


def opened(found: object) -> Path:
    """The path of the file a judgment gave."""
    match found:
        case ManuscriptFile() as file:
            return file.path
        case BadPath() | OutsideTree() | NotAFile():
            raise AssertionError(found)
        case _:
            raise AssertionError(found)


@pytest.mark.parametrize(("real", "asked"), [(NFD, NFC), (NFC, NFD), (NFC, NFC), (NFD, NFD)])
def test_a_file_opens_by_either_spelling_under_the_name_its_folder_lists(tree, real, asked):
    """The folder's name and the file's are both spelled another way; the answer is the real file's own name."""
    root, state = tree
    (root / real).mkdir()
    (root / real / (real + ".tex")).write_text("x\n", encoding="utf-8")
    for named in (asked + "/" + asked + ".tex", str(root / asked / (asked + ".tex"))):
        found = file_in_tree(named, root, state)
        assert opened(found) == root / real / (real + ".tex")
        assert isinstance(found, ManuscriptFile) and found.read_bounded(10) is not None
    assert tree_part(root / asked / (asked + ".tex"), root, state) == Path(real) / (real + ".tex")


def test_two_files_that_differ_only_in_spelling_stay_two(tree):
    """Each spelling opens its own file when both are there."""
    root, state = tree
    two_spellings(root)
    for name in (NFC, NFD):
        (root / (name + ".tex")).write_text(ascii(name), encoding="utf-8")
    for name in (NFC, NFD):
        path = opened(file_in_tree(name + ".tex", root, state))
        assert path.name == name + ".tex" and path.read_text(encoding="utf-8") == ascii(name)


def test_a_third_spelling_of_two_files_names_neither(tree):
    """A name that equals neither of two files is not guessed at: it stays as asked, and no file is there."""
    root, state = tree
    two_spellings(root)
    mixed = unicodedata.normalize("NFC", "그림") + unicodedata.normalize("NFD", "é")
    assert mixed not in (NFC, NFD)
    for name in (NFC, NFD):
        (root / name).write_text("x", encoding="utf-8")
    assert file_in_tree(mixed, root, state) == NotAFile()
    assert listed_path(root, Path(mixed)) == Path(mixed)


def test_a_missing_file_keeps_the_name_it_was_asked_by(tree):
    """No entry has the name in any spelling, or a folder on the way is missing: the path is as asked."""
    root, state = tree
    (root / NFD).mkdir()
    assert tree_part(root / NFC / (NFC + ".tex"), root, state) == Path(NFD) / (NFC + ".tex")
    assert tree_part(root / "none" / NFC, root, state) == Path("none") / NFC


def test_a_root_in_another_spelling_is_the_same_root(tmp_path):
    """An absolute path through the other spelling of the manuscript's own folder is below it."""
    base, state = tmp_path.resolve(), tmp_path.resolve() / "state"
    root = base / NFD
    root.mkdir()
    (root / "a.tex").write_text("x", encoding="utf-8")
    assert opened(file_in_tree(str(base / NFC / "a.tex"), root, state)) == root / "a.tex"


def test_a_second_folder_of_the_roots_name_in_another_spelling_is_outside(tmp_path):
    """With a folder of each spelling on the disk, a path through the other one is not below the manuscript's own."""
    two_spellings(tmp_path)
    base, state = tmp_path.resolve(), tmp_path.resolve() / "state"
    root = base / NFD
    root.mkdir()
    (base / NFC).mkdir()
    (base / NFC / "a.tex").write_text("y", encoding="utf-8")
    assert file_in_tree(str(base / NFC / "a.tex"), root, state) == OutsideTree()


def test_another_spelling_opens_nothing_the_tree_leaves_out(tree):
    """A link, a dot-named entry and the state folder are judged by the entry the name was found to be."""
    root, state = tree
    outside = root.parent / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (root / (NFD + "1")).symlink_to(outside)
    (root / ("." + NFD)).write_text("secret", encoding="utf-8")
    held = root / (NFD + "2")
    held.mkdir()
    (held / "people.json").write_text("{}", encoding="utf-8")
    assert file_in_tree(NFC + "1", root, state) == OutsideTree()
    assert file_in_tree("." + NFC, root, state) == OutsideTree()
    assert file_in_tree(NFC + "2/people.json", root, held) == OutsideTree()


def test_names_are_compared_in_one_form():
    """same_name ignores the spelling and nothing else; name_among prefers the exact name and guesses between none."""
    assert same_name(NFC, NFD) and not same_name("a", "A") and not same_name("ﬁ", "fi")
    assert name_among(NFC, ["x", NFD]) == NFD
    assert name_among(NFC, [NFD, NFC]) == NFC
    mixed = unicodedata.normalize("NFC", "그림") + unicodedata.normalize("NFD", "é")
    assert name_among(mixed, [NFC, NFD]) is None
    assert name_among("x", []) is None
