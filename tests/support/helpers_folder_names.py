"""One folder under two names, for the tests of the rule that tells the state folder by the folder itself, and two files
whose names differ only in how Unicode spells them.

macOS opens a folder under any letter case and any composition of its accents; most Linux disks do not. another_name
gives a test the second name on both: the disk's own where the disk has one, else a copy of the folder that the rule
is told is the same folder. two_spellings is for the tests that need the opposite, a disk that keeps the two apart.
"""

import contextlib
import shutil
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import pytest

from limn.platform import files


def two_spellings(folder: Path) -> None:
    """Skip the test where folder's disk takes a composed name and the same name taken apart for one file, as macOS's
    does: two files of the two spellings cannot stand there."""
    composed, apart = (folder / unicodedata.normalize(form, "probe-\u00e9") for form in ("NFC", "NFD"))
    composed.touch()
    one = apart.exists()
    composed.unlink()
    if one:
        pytest.skip("this disk takes the two spellings of a name for one file")


@contextlib.contextmanager
def another_name(folder: Path, name: str, listed: bool = True) -> Iterator[Path]:
    """The path of the existing folder under another name beside it. On a disk where that name does not open the folder,
    what stands at the path and below it is reported as what stands at the folder - and as a folder where one stands -
    and with listed a copy of the folder is made there, so that its files open; without it the folder's parent lists the
    folder alone, as a disk with two names for it does. The copy is removed again."""
    other = folder.with_name(name)
    if other.exists():
        yield other
        return
    standing_at, is_dir = files._standing_at, Path.is_dir

    def itself(at: Path) -> Path:
        """The place under the folder's own name, whichever of the two names it is asked by."""
        return folder / at.relative_to(other) if at.is_relative_to(other) else at

    def one_folder(at: Path) -> files.FolderIdentity | None:
        """What stands at the place itself."""
        return standing_at(itself(at))

    def one_is_dir(at: Path, **options: bool) -> bool:
        """Whether the place itself is a folder: a folder with two names is not away under the second."""
        return is_dir(itself(at), **options)

    if listed:
        shutil.copytree(folder, other)
    try:
        with mock.patch.object(files, "_standing_at", one_folder), mock.patch.object(Path, "is_dir", one_is_dir):
            yield other
    finally:
        shutil.rmtree(other, ignore_errors=True)
