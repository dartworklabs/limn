"""The home's own decisions: ids, which paper a manuscript is, the list's order and the waits after a death."""

from pathlib import Path

import pytest
from hypothesis import given, strategies as st

from limn.home import rules
from limn.home.values import (
    Branch,
    BuildRoot,
    FolderSource,
    GithubSource,
    Login,
    MainFile,
    Moment,
    Paper,
    PaperId,
    Papers,
    Ready,
    Removed,
    RepositoryName,
    RepositoryNumber,
    Title,
)

READY = Ready()


def github(name: str, number: int = 1) -> GithubSource:
    """A repository."""
    return GithubSource(RepositoryNumber(number), RepositoryName(name), Branch("main"))


def paper(wanted: str, source: GithubSource | FolderSource, standing: object = READY, main: str = "main.tex") -> Paper:
    """A paper of source."""
    return Paper(
        PaperId(wanted),
        standing,
        source,
        MainFile(main),
        BuildRoot("."),
        Title("t"),
        Login("alice@example.com"),
        Moment("2027-01-01 09:00:00"),
    )


@pytest.mark.parametrize(
    ("name", "wanted"),
    [
        ("example/heat-pump", "heat-pump"),
        ("example/Heat_Pump.v2", "heat-pump-v2"),
        ("example/논문", "paper"),
        ("example/___", "paper"),
        ("example/" + "a" * 39 + "-b", "a" * 39),
    ],
)
def test_an_id_is_the_repositorys_name_in_plain_letters(name: str, wanted: str) -> None:
    """A name without one usable letter still gives an address."""
    assert rules.paper_id(github(name)) == wanted


@given(st.text(max_size=60), st.integers(0, 12))
def test_every_id_is_an_address_and_new(name: str, taken: int) -> None:
    """Whatever the name and however many papers had it, the id fits the addresses and is nobody else's."""
    wanted = rules.id_of(RepositoryName("example/" + name.replace("/", "")))
    used: set[PaperId] = set()
    for _ in range(taken + 1):
        given_id = rules.free_id(wanted, used)
        assert rules.ID_RE.fullmatch(given_id)
        assert given_id not in used
        used.add(given_id)


def test_a_manuscript_is_found_again_after_a_rename_or_a_removal() -> None:
    """A repository is its number, not its name. The listed paper wins over one taken off earlier."""
    old = paper("a", github("example/a"), Removed())
    now = paper("b", github("example/a"))
    renamed = github("example/other")
    assert rules.paper_of(Papers((old,)), renamed, MainFile("main.tex")) is old
    assert rules.paper_of(Papers((old, now)), renamed, MainFile("main.tex")) is now
    assert rules.paper_of(Papers((now, old)), renamed, MainFile("main.tex")) is now
    assert rules.paper_of(Papers((now,)), github("example/a", 2), MainFile("main.tex")) is None
    assert rules.paper_of(Papers((now,)), renamed, MainFile("other.tex")) is None
    folder = FolderSource(Path("/srv/x"), pulled=False)
    assert rules.paper_of(Papers((now, paper("c", folder))), folder, MainFile("main.tex")) is not None


def test_papers_that_wait_for_the_reader_come_first_then_the_latest() -> None:
    """Order of the list."""
    rows = [
        rules.Row(PaperId("old"), False, Moment("2026-01-01 00:00:00")),
        rules.Row(PaperId("new"), False, Moment("2026-12-01 00:00:00")),
        rules.Row(PaperId("silent"), False, None),
        rules.Row(PaperId("waits-old"), True, Moment("2025-01-01 00:00:00")),
        rules.Row(PaperId("waits"), True, Moment("2025-02-01 00:00:00")),
    ]
    assert rules.in_order(rows) == ("waits", "waits-old", "new", "old", "silent")


def test_a_server_that_keeps_dying_waits_longer_and_is_then_left() -> None:
    """One, two, four, eight seconds, and no start after the fifth death in ten minutes; deaths long ago do not count."""
    deaths = [rules.Seconds(float(moment)) for moment in (0, 10, 20, 30)]
    waits = [rules.after_death(deaths[: n + 1]) for n in range(4)]
    assert waits == [rules.RestartAfter(rules.Seconds(s)) for s in (1, 2, 4, 8)]
    assert rules.after_death([*deaths, rules.Seconds(40)]) == rules.GiveUp()
    assert rules.after_death([*deaths, rules.Seconds(700)]) == rules.RestartAfter(rules.Seconds(1))


def test_one_file_is_one_paper_whichever_folder_was_named() -> None:
    """Two papers of one manuscript would split its pins. Two manuscripts of one folder are two."""
    wide = paper("wide", FolderSource(Path("/srv/heat"), False), main="paper/main.tex")
    papers = Papers((wide,))
    assert rules.paper_of(papers, FolderSource(Path("/srv/heat/paper"), True), MainFile("main.tex")) is wide
    assert rules.paper_of(papers, FolderSource(Path("/srv/heat"), False), MainFile("main.tex")) is None
    assert rules.paper_of(papers, github("example/heat"), MainFile("paper/main.tex")) is None
    assert rules.counts_from_elsewhere(wide, FolderSource(Path("/srv/heat/paper"), False))
    assert not rules.counts_from_elsewhere(wide, FolderSource(Path("/srv/heat"), True))
