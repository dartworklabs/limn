"""The run's copies of the lines each file had at its last re-sync (copies_store.SyncedCopies, ADR-0063 D1).

Run: uv run pytest -q src/limn/pins/location/tests/test_copies_store.py
"""

from limn.pins.location.copies_store import SyncedCopies


def test_get_of_an_unknown_key_is_none():
    """No version kept under that path or mtime, and no mtime at all (a pin never synced): None."""
    copies = SyncedCopies()
    copies.put("main.tex", 1.0, ["one"])
    assert copies.get("other.tex", 1.0) is None
    assert copies.get("main.tex", 2.0) is None
    assert copies.get("main.tex", None) is None


def test_keeps_two_versions_per_path():
    """A third version pushes out the oldest; the two newest stay, as the lines they were put with."""
    copies = SyncedCopies()
    for mtime in (1.0, 2.0, 3.0):
        copies.put("main.tex", mtime, ["version %d" % mtime])
    assert copies.get("main.tex", 1.0) is None
    assert list(copies.get("main.tex", 2.0) or []) == ["version 2"]
    assert list(copies.get("main.tex", 3.0) or []) == ["version 3"]


def test_an_existing_key_is_never_overwritten():
    """Two reads within one clock tick: the version read first stays, since the pins were synced against it."""
    copies = SyncedCopies()
    copies.put("main.tex", 1.0, ["first read"])
    copies.put("main.tex", 1.0, ["second read"])
    assert list(copies.get("main.tex", 1.0) or []) == ["first read"]


def test_the_copy_is_not_the_callers_list():
    """The caller changing its list afterwards does not change the kept version."""
    copies = SyncedCopies()
    lines = ["one", "two"]
    copies.put("main.tex", 1.0, lines)
    lines.append("three")
    assert list(copies.get("main.tex", 1.0) or []) == ["one", "two"]


def test_a_version_over_the_cap_is_not_kept():
    """A version longer than version_chars (counting one per line break) is not kept; one within it is."""
    copies = SyncedCopies(version_chars=10)
    copies.put("big.tex", 1.0, ["0123456789"])
    copies.put("small.tex", 1.0, ["012345678"])
    assert copies.get("big.tex", 1.0) is None
    assert copies.get("small.tex", 1.0) is not None


def test_the_least_recently_used_path_goes_first_over_the_total():
    """Three paths of 6 characters each within a total of 15: the path neither put nor got last goes, all its
    versions with it."""
    copies = SyncedCopies(total_chars=15)
    copies.put("a.tex", 1.0, ["aaaaa"])
    copies.put("b.tex", 1.0, ["bbbbb"])
    assert copies.get("a.tex", 1.0) is not None  # a is now used more recently than b
    copies.put("c.tex", 1.0, ["ccccc"])
    assert copies.get("b.tex", 1.0) is None
    assert copies.get("a.tex", 1.0) is not None
    assert copies.get("c.tex", 1.0) is not None
