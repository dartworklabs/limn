"""What a home keeps a copy of, and what comes back from it."""

import json
import os
import re
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from limn.home import restore_service
from limn.home.adding_service import Added
from limn.home.archive_store import ArchiveUnusable, unpack
from limn.home.backup_service import last_turn, made_at, newest_of, outdated
from limn.home.control_application import HomeNotRunning, ask_home
from limn.home.settings_parse import BackupPlan
from limn.home.state_service import put_state
from limn.home.values import PaperId

from helpers_papers_home import ALICE, BOB, CAROL, Bench, bench, until


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Bench]:
    """A home whose stand-in servers copy their state as the real ones do."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run)) as made:
        until(lambda: (made.data / ".home.run").exists())
        yield made


def moment(text: str) -> datetime:
    """A moment of this server's clock."""
    return datetime.fromisoformat(text)


def state_of(home: Bench, paper: str) -> Path:
    """Where the paper's pins are."""
    return home.data / "papers" / paper / "state"


def with_pins(home: Bench, name: str, *pins: int) -> str:
    """A paper with pins of these numbers; its id."""
    paper = home.add(name, BOB)
    write_pins(home, paper, *pins)
    return paper


def write_pins(home: Bench, paper: str, *pins: int) -> None:
    """Make these the paper's pins."""
    state = state_of(home, paper)
    (state / "pins.jsonl").write_text("".join('{"id": %d}\n' % pin for pin in pins))
    (state / "pins.seq").write_text("%d" % max(pins, default=0))


def backed_up(home: Bench) -> Path:
    """A backup made now."""
    answer = ask_home(home.data, {"do": "backup"})
    assert "error" not in answer, answer
    return Path(answer["file"])


# ---------------------------------------------------------------- when


def test_a_backup_is_due_at_its_hour_or_at_the_next_start() -> None:
    """The last turn before now decides, whatever day it was."""
    plan = BackupPlan(at="03:00")
    assert last_turn(plan, moment("2027-01-02T03:00:00")) == moment("2027-01-02T03:00:00")
    assert last_turn(plan, moment("2027-01-02T02:59:59")) == moment("2027-01-01T03:00:00")


def test_only_old_backups_go_and_never_the_newest() -> None:
    """A home that was off for a month still has the last week's."""
    now = moment("2027-02-01T03:00:00")
    daily = [now - timedelta(days=days) for days in range(20)]
    assert outdated(daily[::-1], 14, now) == tuple(sorted(daily[15:]))
    assert outdated(daily[16:], 14, now) == ()
    assert outdated(daily[:3], 1, now) == (daily[2],)


def test_a_clock_that_jumped_costs_no_backup() -> None:
    """Far ahead, every backup looks old: the newest week stays. Back again, the one from the future is not taken for
    today's."""
    daily = [moment("2027-02-01T03:00:00") - timedelta(days=days) for days in range(14)]
    ahead = moment("2099-01-01T03:00:00")
    assert set(daily[:6]).isdisjoint(outdated([*daily, ahead], 14, ahead))
    assert newest_of([*daily, ahead], moment("2027-02-01T09:00:00")) == daily[0]
    assert newest_of([ahead], moment("2027-02-01T09:00:00")) is None
    assert ahead not in outdated([*daily, ahead], 1, moment("2027-02-01T09:00:00"))


def test_only_this_home_s_backups_are_counted() -> None:
    """Two homes may keep theirs in one folder."""
    assert made_at("limn-lab-20270101-030000.tar.gz", "lab") == moment("2027-01-01T03:00:00")
    for name in ("limn-lab-2-20270101-030000.tar.gz", "limn-lab-20271301-030000.tar.gz", "notes.tar.gz"):
        assert made_at(name, "lab") is None


def test_the_first_backup_is_made_without_being_asked_for(home: Bench) -> None:
    """As soon as there is a paper, and the list says when it was."""
    assert home.get("/api/home").json["backup"]["at"] is None
    home.home.backups.look()
    assert not list((home.data / "backups").iterdir())  # nothing to keep yet
    home.add("heat")
    home.home.backups.look()
    said = home.get("/api/home").json["backup"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", said["at"])
    assert (said["error"], said["same_disk"]) == (None, True)
    assert home.get("/api/home", BOB).json["backup"]["same_disk"] is False  # only an owner can do something about it
    (home.data / "backups" / ".limn-home-20270101-030000.tar.gz.part").write_text("of a home that was killed")
    (home.data / "backups" / ".limn-other-20270101-030000.tar.gz.part").write_text("another home's")
    home.home.backups.look()
    assert len(list((home.data / "backups").glob("limn-*"))) == 1
    backed_up(home)
    assert [path.name for path in (home.data / "backups").glob(".*")] == [".limn-other-20270101-030000.tar.gz.part"]


def test_a_backup_that_fails_says_why_and_is_tried_again_later(home: Bench, tmp_path: Path) -> None:
    """A disk that is not there is not taken for an empty folder."""
    home.add("heat")
    away = tmp_path / "disk"
    settings = json.loads((home.data / "settings.json").read_text())
    (home.data / "settings.json").write_text(json.dumps({**settings, "backup": {"folder": str(away)}}))
    home.home.backups.look()
    said = home.get("/api/home").json["backup"]
    assert said["reason"] == "backup_failed" and str(away) in said["error"]
    assert not away.exists()
    home.home.backups.make()
    away.mkdir()
    home.home.backups.look()
    assert not list(away.iterdir())  # within the hour
    home.home.backups._tried -= 3601
    home.home.backups.look()
    assert len(list(away.iterdir())) == 1
    assert home.get("/api/home").json["backup"]["error"] is None


# ---------------------------------------------------------------- what


def test_a_backup_holds_what_cannot_be_made_again_and_no_key_to_github(home: Bench) -> None:
    """The list, the people, and every paper's state without its builds."""
    paper, gone = with_pins(home, "heat", 1, 2, 7), with_pins(home, "old", 1)
    assert home.post("/api/papers/%s/remove" % gone).status == 200
    for made_again in ("build", "pages-1"):
        (state_of(home, paper) / made_again).mkdir()
        (state_of(home, paper) / made_again / "page.png").write_bytes(b"png")
    (home.data / "github.json").write_text("the secret")
    (home.data / "access" / "tokens.json").write_text('{"version": 1, "tokens": []}')
    path = backed_up(home)
    assert path.stat().st_mode & 0o777 == 0o600
    with tarfile.open(path) as archive:
        names = set(archive.getnames())
    state = "papers/%s/state/" % paper
    assert {"papers.json", "settings.json", "access/people.json", "access/access.json", "access/tokens.json"} <= names
    assert {state + "pins.jsonl", state + "pins.seq", "papers/%s/state/pins.jsonl" % gone} <= names
    assert not [name for name in names if "build/" in name or "pages-" in name or "github" in name or ".lock" in name]
    contents = unpack(path, None)
    assert dict(contents.pins) == {paper: 3, gone: 1}
    assert not (home.data / ".backup").exists()


def test_a_paper_that_runs_copies_its_own_state_and_one_that_does_not_is_copied(home: Bench) -> None:
    """Only the running server knows when its files fit each other."""
    runs, stands = with_pins(home, "runs", 1), with_pins(home, "stands", 1)
    home.home.supervisor.stop(stands)
    backed_up(home)
    assert "POST /_home/snapshot" in (state_of(home, runs) / "asked").read_text()
    asked = state_of(home, stands) / "asked"
    assert not asked.exists() or "snapshot" not in asked.read_text()


def test_a_damaged_backup_is_no_backup(home: Bench, tmp_path: Path) -> None:
    """One changed byte, a file that is missing, and one that leads out of the folder."""
    paper = with_pins(home, "heat", 1, 2)
    path = backed_up(home)
    whole = tmp_path / "whole"
    with tarfile.open(path) as archive:
        archive.extractall(whole, filter="data")
    pins = whole / "papers" / paper / "state" / "pins.jsonl"

    def packed(*names: str) -> Path:
        """An archive of these files of the folder."""
        made = tmp_path / "other.tar.gz"
        subprocess.run(["tar", "-C", str(whole), "-P", "-czf", str(made), *names], check=True, timeout=20)
        return made

    names = [n for n in json.loads((whole / "manifest.json").read_text())["files"]]
    unpack(packed("manifest.json", *names), None)
    with pytest.raises(ArchiveUnusable, match="missing"):
        unpack(packed("manifest.json", *names[1:]), None)
    with pytest.raises(ArchiveUnusable, match="which its list"):
        unpack(packed("manifest.json", *names, "../whole/manifest.json"), None)
    pins.write_text(pins.read_text().replace("2", "3"))
    with pytest.raises(ArchiveUnusable, match="damaged"):
        unpack(packed("manifest.json", *names), None)
    for text in ('{"schema": "limn-backup/1"}', "no json"):
        (whole / "manifest.json").write_text(text)
        with pytest.raises(ArchiveUnusable):
            unpack(packed("manifest.json", *names), None)
    with pytest.raises(ArchiveUnusable):
        unpack(pins, None)


@pytest.mark.parametrize("name", ["../out", "/etc/out", "a/../../out", ""])
def test_a_backup_writes_nowhere_else(tmp_path: Path, name: str) -> None:
    """A name that leads out is refused with the list of contents, before anything is written."""
    manifest = {"schema": "limn-backup/1", "home": "lab", "at": "x", "papers": {}, "files": {name: [0, "0"]}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    subprocess.run(["tar", "-C", str(tmp_path), "-czf", str(tmp_path / "a"), "manifest.json"], check=True, timeout=20)
    with pytest.raises(ArchiveUnusable, match="names"):
        unpack(tmp_path / "a", lambda wanted: tmp_path / "taken" / wanted)
    assert not (tmp_path / "taken").exists()


# ---------------------------------------------------------------- back


def test_a_paper_s_pins_come_back_and_its_numbers_go_on(home: Bench) -> None:
    """What was there since is kept beside it, and no number is given twice."""
    paper, other = with_pins(home, "heat", 1, 2), with_pins(home, "other", 5)
    path = backed_up(home)
    write_pins(home, paper, 1, 2, 3, 9)
    write_pins(home, other, 5, 6)
    answer = ask_home(home.data, {"do": "restore", "archive": str(path), "paper": paper})
    (back,) = answer["papers"]
    assert (back["id"], back["pins"]) == (paper, 2)
    assert (state_of(home, paper) / "pins.jsonl").read_text() == '{"id": 1}\n{"id": 2}\n'
    assert (state_of(home, paper) / "pins.seq").read_text() == "9"
    assert (Path(back["kept"]) / "pins.jsonl").read_text().count("\n") == 4
    assert (state_of(home, other) / "pins.seq").read_text() == "6"
    until(lambda: home.line(paper)["answering"])
    # Again: the highest number is in the folder that was put aside.
    (state_of(home, paper) / "pins.seq").write_text("2")
    ask_home(home.data, {"do": "restore", "archive": str(path), "paper": paper})
    assert (state_of(home, paper) / "pins.seq").read_text() == "9"


def test_people_and_tokens_do_not_come_back(home: Bench) -> None:
    """Who was sent away stays away, and a token that was ended stays ended."""
    with_pins(home, "heat", 1)
    path = backed_up(home)
    now = {"version": 1, "people": [{"login": ALICE, "name": "A", "role": "owner"}]}
    (home.data / "access" / "people.json").write_text(json.dumps(now))
    (home.data / "access" / "tokens.json").write_text('{"version": 1, "tokens": []}')
    assert "error" not in ask_home(home.data, {"do": "restore", "archive": str(path)})
    assert json.loads((home.data / "access" / "people.json").read_text()) == now
    assert home.get("/", BOB).status == 403


def test_a_paper_that_was_taken_off_or_lost_comes_back_with_its_pins(home: Bench) -> None:
    """By its name when it was taken off; with everything when the list lost it."""
    paper, lost = with_pins(home, "heat", 1), with_pins(home, "lost", 4)
    path = backed_up(home)
    assert home.post("/api/papers/%s/remove" % paper).status == 200
    home.home.desk.forget(Added(home.home.desk.paper(PaperId(lost))))
    answer = ask_home(home.data, {"do": "restore", "archive": str(path)})
    assert {one["id"] for one in answer["papers"]} == {paper, lost}
    assert [one["id"] for one in home.get("/api/papers").json["papers"]] == [lost]
    until(lambda: home.line(lost)["answering"])
    told = {one["id"]: one["added"] for one in answer["papers"]}
    assert told == {paper: None, lost: {"place": str(home.papers / "lost"), "serve_args": []}}
    ask_home(home.data, {"do": "restore", "archive": str(path), "paper": paper})
    until(lambda: home.line(paper)["answering"])
    assert (state_of(home, lost) / "pins.seq").read_text() == "4"


def test_a_paper_comes_back_to_those_who_saw_it_and_a_limit_of_now_goes_first(home: Bench) -> None:
    """Nobody learns of a limited paper by a restore, and who was sent away since does not come back with it."""
    paper, other = with_pins(home, "heat", 1), with_pins(home, "other", 2)
    for one in (paper, other):
        limits = {"readers": {"people": [BOB], "groups": []}}
        assert home.post("/api/papers/%s/readers" % one, limits).status == 200
    path = backed_up(home)
    for one in (paper, other):
        home.home.desk.forget(Added(home.home.desk.paper(PaperId(one))))
        assert home.post("/api/papers/%s/readers" % one, {"readers": None}).status == 404
    (home.data / "access" / "readers.json").write_text(
        json.dumps({"version": 1, "groups": [], "papers": {other: {"people": [], "groups": []}}})
    )
    answer = ask_home(home.data, {"do": "restore", "archive": str(path)})
    assert {one["id"] for one in answer["papers"]} == {paper, other}
    until(lambda: home.line(paper)["answering"] and home.line(other)["answering"])
    assert {one["id"] for one in home.get("/api/papers", BOB).json["papers"]} == {paper}
    assert home.get("/api/papers", CAROL).json["papers"] == []


def test_a_backup_whose_readers_cannot_be_read_gives_the_paper_to_owners(home: Bench) -> None:
    """It may have been limited: nobody can say to whom."""
    paper = with_pins(home, "heat", 1)
    (home.data / "access" / "readers.json").write_text("{")
    path = backed_up(home)
    home.home.desk.forget(Added(home.home.desk.paper(PaperId(paper))))
    (home.data / "access" / "readers.json").unlink()
    ask_home(home.data, {"do": "restore", "archive": str(path)})
    until(lambda: home.line(paper)["answering"])
    assert home.get("/api/papers", BOB).json["papers"] == []


def test_nothing_changes_when_a_backup_cannot_be_used(home: Bench, tmp_path: Path) -> None:
    """A damaged one, one that is not there, and a paper it does not have."""
    paper = with_pins(home, "heat", 1)
    path = backed_up(home)
    bad = tmp_path / "bad.tar.gz"
    bad.write_bytes(path.read_bytes()[:-200])
    for archive, wanted, reason in (
        (bad, None, "restore_failed"),
        (tmp_path / "none", None, "restore_failed"),
        (path, "nobody", "not_found"),
    ):
        answer = ask_home(home.data, {"do": "restore", "archive": str(archive), "paper": wanted})
        assert answer["reason"] == reason
    assert not list((home.data / "papers" / paper).glob("state.before-*"))
    assert home.line(paper)["answering"]


def test_a_number_that_cannot_be_read_stops_a_restore_before_it_begins(home: Bench) -> None:
    """Of the last paper as of the first."""
    papers = [with_pins(home, name, 1) for name in ("heat", "other")]
    path = backed_up(home)
    count = state_of(home, papers[1]) / "pins.seq"
    count.unlink()
    count.mkdir()
    assert ask_home(home.data, {"do": "restore", "archive": str(path)})["reason"] == "restore_failed"
    for paper in papers:
        assert not list((home.data / "papers" / paper).glob("state.before-*"))
        assert home.line(paper)["answering"]


def test_a_restore_that_fails_half_way_says_how_far_it_came(home: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """And the server of the paper it failed at runs again, over the pins it had."""
    first, second = with_pins(home, "heat", 1), with_pins(home, "other", 2)
    path = backed_up(home)
    write_pins(home, second, 2, 3)

    def failing(folders: object, paper: str, fresh: Path, stamp: str) -> Path | None:
        """Every paper but one."""
        if paper == second:
            raise OSError("no room")
        return put_state(folders, paper, fresh, stamp)

    monkeypatch.setattr(restore_service, "put_state", failing)
    answer = ask_home(home.data, {"do": "restore", "archive": str(path)})
    assert answer["reason"] == "restore_failed"
    assert "no room" in answer["error"] and answer["error"].endswith(first)
    until(lambda: home.line(second)["answering"])
    assert (state_of(home, second) / "pins.seq").read_text() == "3"


def test_two_restores_do_not_run_at_once(home: Bench) -> None:
    """They unpack to one folder."""
    with_pins(home, "heat", 1)
    path = backed_up(home)
    with home.home.control.control.restore.one:
        assert ask_home(home.data, {"do": "restore", "archive": str(path)})["reason"] == "busy"
    assert "error" not in ask_home(home.data, {"do": "restore", "archive": str(path)})


# ---------------------------------------------------------------- the commands' door


def test_only_this_account_reaches_the_commands_door(home: Bench) -> None:
    """A socket nobody else may open, gone with the home."""
    path = Path((home.data / ".home.run").read_text().strip())
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o077 == 0
    assert ask_home(home.data, {"do": "nothing we know"})["reason"] == "bad_field"
    assert ask_home(home.data, ["no object"])["reason"] == "bad_field"
    assert ask_home(home.data, {"do": "remove", "paper": "../x"})["reason"] == "bad_field"
    home.home.control.close()
    with pytest.raises(HomeNotRunning):
        ask_home(home.data, {"do": "papers"})
    assert not os.path.lexists(path)
