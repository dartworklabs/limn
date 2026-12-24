"""The run's copies of the lines each file had at its last re-sync (copies_store.SyncedCopies, ADR-0064 D1).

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


def test_a_key_read_again_with_the_same_lines_stays():
    """The same version read again under the same mtime (every re-sync reads every pinned file): still kept."""
    copies = SyncedCopies()
    copies.put("main.tex", 1.0, ["one read"])
    copies.put("main.tex", 1.0, ["one read"])
    assert list(copies.get("main.tex", 1.0) or []) == ["one read"]


def test_a_key_read_again_with_other_lines_is_given_up():
    """Two writes within one clock tick share an mtime: which of the two lines the pins at that mtime were synced
    against is not known (a dropped batch may have read the first), so neither is used, now or later."""
    copies = SyncedCopies()
    copies.put("main.tex", 1.0, ["first read"])
    copies.put("main.tex", 1.0, ["second read"])
    assert copies.get("main.tex", 1.0) is None
    copies.put("main.tex", 1.0, ["first read"])
    assert copies.get("main.tex", 1.0) is None


def test_given_up_tells_a_version_that_names_two_texts_from_one_that_is_not_kept():
    """given_up is True only for an mtime read with two texts: a save counted in it cannot be followed, while one
    counted in a version that is only gone, or never known, is a different case for its caller."""
    copies = SyncedCopies(versions=1)
    copies.put("main.tex", 1.0, ["first read"])
    assert not copies.given_up("main.tex", 1.0)
    copies.put("main.tex", 1.0, ["second read"])
    assert copies.given_up("main.tex", 1.0)
    assert not copies.given_up("main.tex", 2.0)
    assert not copies.given_up("other.tex", 1.0)
    copies.put("main.tex", 2.0, ["third read"])  # pushes the first version out, and its ambiguity with it
    assert not copies.given_up("main.tex", 1.0)


def test_a_key_read_again_too_large_to_keep_is_given_up_too():
    """The second read at the same mtime is over the cap: it is not kept, and the first is not used for it either."""
    copies = SyncedCopies(version_chars=20)
    copies.put("main.tex", 1.0, ["Head", "old", "Tail"])
    copies.put("main.tex", 1.0, ["Head", "new", "Tail", "padding past the cap"])
    assert copies.get("main.tex", 1.0) is None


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
    """Three paths counted at 11 characters each (a 5-character path, 6 of lines) within a total of 30: the path
    neither put nor got last goes, all its versions with it."""
    copies = SyncedCopies(total_chars=30)
    copies.put("a.tex", 1.0, ["aaaaa"])
    copies.put("b.tex", 1.0, ["bbbbb"])
    assert copies.get("a.tex", 1.0) is not None  # a is now used more recently than b
    copies.put("c.tex", 1.0, ["ccccc"])
    assert copies.get("b.tex", 1.0) is None
    assert copies.get("a.tex", 1.0) is not None
    assert copies.get("c.tex", 1.0) is not None


def test_empty_versions_and_their_paths_count_toward_the_total():
    """An empty file still costs its path: a thousand of them do not all stay within a small total."""
    copies = SyncedCopies(total_chars=100)
    for k in range(1000):
        copies.put("f%03d.tex" % k, 1.0, [])
    kept = [k for k in range(1000) if copies.get("f%03d.tex" % k, 1.0) is not None]
    assert 0 < len(kept) <= 100 // len("f000.tex")
    assert kept[-1] == 999


def test_the_total_holds_for_a_single_path():
    """One path alone over the total gives up its older version; a version over the total is not kept at all."""
    copies = SyncedCopies(total_chars=8)  # "a" and "abc" with its line break: 5
    copies.put("a", 1.0, ["abc"])
    copies.put("a", 2.0, ["abc"])
    assert copies.get("a", 1.0) is None
    assert copies.get("a", 2.0) is not None
    copies.put("b", 1.0, ["0123456789"])
    assert copies.get("b", 1.0) is None
