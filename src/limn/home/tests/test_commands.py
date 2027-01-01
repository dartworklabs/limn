"""The administrator's commands, `limn home ...`, as a person types them: over a home of this process, and over a stopped
one. systemd and tailscale are stand-ins that write down what they are told."""

import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from limn.home import papers_store
from limn.home.adding_service import Added
from limn.home.command_application import CommandTools, cmd_home
from limn.home.contracts import OtherInstance
from limn.home.control_application import ask_home
from limn.home.github_service import Github
from limn.home.github_store import add_token, read_tokens
from limn.home.state_service import put_arrival
from limn.home.values import FolderSource, InstanceName, PaperId
from limn.platform.files import hold_exclusively
from limn.runtime.paths import SERVE_LOCK_FILE
from limn.security.access import load_tokens, token_hash

from helpers_fake_github import TOKEN, fake_github
from helpers_papers_home import ALICE, BOB, Bench, bench, free_port, until

SRC = Path(__file__).resolve().parents[3]
SYSTEMCTL = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$LIMN_TEST/systemctl"
case "$*" in
    *is-active*) [[ -e "$LIMN_TEST/active" ]] ;;
    *" stop "*|*" disable "*) rm -f "$LIMN_TEST/active" ;;
    *" start "*|*" enable "*|*" restart "*) touch "$LIMN_TEST/active" ;;
esac
"""


@dataclass
class Desk:
    """The administrator's terminal."""

    folder: Path
    home: Bench

    @property
    def config(self) -> Path:
        """Where the instances' configs are."""
        return self.folder / "config"

    def limn(self, *args: str, given: str | None = None) -> subprocess.CompletedProcess[str]:
        """Type a command; given is piped in."""
        env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
        env.update(
            PYTHONPATH=str(SRC),
            HOME=str(self.folder),
            LIMN_CONFIG_DIR=str(self.config),
            LIMN_DATA_ROOT=str(self.folder / "data"),
            LIMN_TEST=str(self.folder),
            LIMN_WAIT="1",
            PATH="%s:%s" % (self.folder / "bin", env["PATH"]),
        )
        return subprocess.run(
            [sys.executable, "-m", "limn", *args],
            input=given or "",
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            check=False,
        )

    def done(self, *args: str, given: str | None = None) -> str:
        """Type a command that succeeds; what it prints."""
        ran = self.limn(*args, given=given)
        assert ran.returncode == 0, ran.stdout + ran.stderr
        return ran.stdout

    def refused(self, *args: str, given: str | None = None) -> str:
        """Type a command that is refused; its one line."""
        ran = self.limn(*args, given=given)
        assert ran.returncode == 1, ran.stdout + ran.stderr
        return ran.stderr

    def paper(self, wanted: str) -> dict:
        """A paper as the running home has it."""
        papers = ask_home(self.home.data, {"do": "papers"})["papers"]
        return next(paper for paper in papers if paper["id"] == wanted)


def terminal(folder: Path, home: Bench) -> Desk:
    """A terminal beside a running home called lab."""
    made = Desk(folder, home)
    made.config.mkdir()
    (made.config / "lab.env").write_text(
        "KIND=home\nPORT=%d\nTS_PORT=9443\nSTATE_DIR=%s\nADDRESS=https://limn.example.ts.net\n" % (home.port, home.data)
    )
    (folder / "bin").mkdir()
    for name, text in (("systemctl", SYSTEMCTL), ("tailscale", "#!/bin/sh\nexit 1\n"), ("loginctl", "#!/bin/sh\n")):
        (folder / "bin" / name).write_text(text)
        (folder / "bin" / name).chmod(0o755)
    return made


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[Desk]:
    """A terminal beside a running home called lab."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run)) as home:
        until(lambda: (home.data / ".home.run").exists())
        yield terminal(tmp_path, home)


@dataclass(frozen=True)
class Old:
    """An instance of one manuscript, as it was before homes."""

    manuscript: Path
    state: Path
    port: int

    def bytes(self) -> dict[str, bytes]:
        """What its state folder holds."""
        return {
            str(path.relative_to(self.state)): path.read_bytes() for path in self.state.rglob("*") if path.is_file()
        }


def instance(desk: Desk, name: str = "pump", *extra: str) -> Old:
    """Set an instance up that has three pins, one of them open, a person and a token."""
    manuscript = desk.home.manuscript(name + "-paper")
    state = desk.folder / "data" / name / "state"
    state.mkdir(parents=True)
    rows = [
        {"id": pid, "file": str(manuscript / "main.tex"), "lo": 1, "hi": 2, "page": 1, "note": "n", "done": pid != 2}
        for pid in (1, 2, 4)
    ]
    (state / "pins.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    (state / "pins.seq").write_text("4")
    (state / "summary.json").write_text(json.dumps(summary(3, 1)))  # what the stand-in server will say
    people = [
        {"login": BOB, "name": "Bob", "role": "owner"},
        {"login": "erin@example.com", "name": "", "role": "editor"},
    ]
    (state / "people.json").write_text(json.dumps({"version": 1, "people": people}))
    token = {"id": "aaaa1111", "name": "agent", "hash": token_hash("limn_old"), "created": "2026-01-01 00:00:00"}
    (state / "tokens.json").write_text(json.dumps({"version": 1, "tokens": [token]}))
    port = free_port()  # the home listens on it afterwards
    (desk.config / ("%s.env" % name)).write_text(
        "MANUSCRIPT=%s\nPORT=%d\nTS_PORT=8555\nSTATE_DIR=%s\nLABEL=Pump\n%s"
        % (manuscript, port, state, "".join(line + "\n" for line in extra))
    )
    (desk.folder / "active").touch()
    return Old(manuscript, state, port)


def summary(pins: int, opened: int) -> dict:
    """What a paper's server says to the home."""
    return {"pins": pins, "open": opened, "review": {}}


def started(desk: Desk) -> list[str]:
    """What systemd was told to start or stop."""
    path = desk.folder / "systemctl"
    lines = path.read_text().splitlines() if path.exists() else []
    return [line for line in lines if " start " in line or " stop " in line or "disable" in line or "enable" in line]


# ---------------------------------------------------------------- an instance comes in


def test_an_instance_comes_in_with_its_pins_and_stays_as_it_was(desk: Desk) -> None:
    """Its pins and numbers are the paper's; its own folder and config are not touched; its server is off."""
    old = instance(desk)
    before, config = old.bytes(), (desk.config / "pump.env").read_bytes()
    said = desk.done("home", "import", "pump", "--yes")
    paper, state = desk.paper("pump"), desk.home.data / "papers" / "pump" / "state"
    assert (paper["title"], paper["main"], paper["last"]) == ("Pump", "main.tex", 4)
    assert paper["source"] == {"kind": "folder", "folder": str(old.manuscript), "pulled": False}
    assert paper["former"]["port"] == old.port
    assert (state / "pins.jsonl").read_bytes() == before["pins.jsonl"]
    assert not (state / "tokens.json").exists() and not (state / "people.json").exists()
    assert {name: data for name, data in old.bytes().items() if name != ".serve.lock"} == before
    assert (desk.config / "pump.env").read_bytes() == config
    assert not (desk.folder / "active").exists()
    assert "https://limn.example.ts.net/p/pump/" in said and "limn home settle pump" in said


def test_its_tokens_open_that_paper_alone(desk: Desk) -> None:
    """An agent of the instance goes on with its token, and reaches no other paper with it."""
    instance(desk)
    desk.home.add("other", BOB)
    desk.done("home", "import", "pump", "--yes")
    rows = load_tokens(desk.home.data / "access")
    assert token_hash("limn_old") in {row["hash"] for row in rows}
    assert {row["paper"] for row in rows} == {"pump"}
    bearer = {"Authorization": "Bearer limn_old"}
    assert desk.home.get("/p/pump/api/pins", None, headers=bearer).status == 200
    assert desk.home.get("/p/other/api/pins", None, headers=bearer).status in (401, 403)
    assert desk.home.get("/api/home", None, headers=bearer).status in (401, 403)


def test_agents_that_needed_no_token_get_one(desk: Desk) -> None:
    """A home lets nobody in without one. The file is where the skill looks, and this account alone reads it."""
    instance(desk)
    said = desk.done("home", "import", "pump", "--yes")
    file = desk.config / "pump.token"
    assert str(file) in said and file.stat().st_mode & 0o777 == 0o600
    bearer = {"Authorization": "Bearer " + file.read_text().strip()}
    assert desk.home.get("/p/pump/api/pins", None, headers=bearer).status == 200
    assert file.read_text().strip() not in said


@pytest.mark.parametrize(("option", "there"), [((), False), (("--with-people",), True)])
def test_its_people_come_only_when_asked_for(desk: Desk, option: tuple[str, ...], there: bool) -> None:
    """Whoever owned one paper does not own the home, and who is on its list keeps the role there."""
    instance(desk)
    said = desk.done("home", "import", "pump", "--yes", *option)
    people = json.loads((desk.home.data / "access" / "people.json").read_text())["people"]
    roles = {row["login"]: row["role"] for row in people}
    assert roles[BOB] == "editor" and roles[ALICE] == "owner"
    assert roles.get("erin@example.com") == ("editor" if there else None)
    assert ("not on the home's list: erin@example.com" in said) is not there  # alice and bob are on it already


def test_an_instance_that_does_not_arrive_whole_goes_on(desk: Desk) -> None:
    """The new server sees another number of pins: the paper goes, and the instance runs again."""
    old = instance(desk)
    (old.state / "summary.json").write_text(json.dumps(summary(2, 1)))
    said = desk.refused("home", "import", "pump", "--yes")
    assert "runs again" in said
    assert ask_home(desk.home.data, {"do": "papers"})["papers"] == []
    assert any("start" in line or "enable" in line for line in started(desk)[1:])
    assert load_tokens(desk.home.data / "access") == [] and not (desk.config / "pump.token").exists()


def test_an_import_whose_home_ended_goes_on_where_it_was(desk: Desk) -> None:
    """The paper is there, and nobody took its tokens over: the same command again does the rest, and doubles nothing."""
    instance(desk)
    desk.done("home", "import", "pump", "--yes")
    tokens, file = desk.home.data / "access" / "tokens.json", desk.config / "pump.token"
    tokens.write_text('{"version": 1, "tokens": []}')
    file.unlink()
    (desk.home.data / "papers" / "pump" / "state" / "summary.json").write_text(json.dumps(summary(5, 2)))  # two since
    said = desk.done("home", "import", "pump", "--yes")
    assert "is a paper of 'lab' now" in said and file.exists()
    assert token_hash("limn_old") in {row["hash"] for row in load_tokens(desk.home.data / "access")}
    assert [one["id"] for one in ask_home(desk.home.data, {"do": "papers"})["papers"]] == ["pump"]
    count = len(load_tokens(desk.home.data / "access"))
    desk.done("home", "import", "pump", "--yes")
    assert len(load_tokens(desk.home.data / "access")) == count


def pins_of(desk: Desk) -> list[int]:
    """The numbers of the pins the home has of the paper pump."""
    lines = (desk.home.data / "papers" / "pump" / "state" / "pins.jsonl").read_text().splitlines()
    return [json.loads(line)["id"] for line in lines]


def one_more(state: Path, number: int) -> None:
    """A pin that somebody makes in a state folder."""
    file = state / "pins.jsonl"
    last = json.loads(file.read_text().splitlines()[-1])
    with file.open("a") as pins:
        pins.write(json.dumps({**last, "id": number, "done": False}) + "\n")
    (state / "pins.seq").write_text(str(number))


def came_and_went(desk: Desk) -> Old:
    """An instance that came in, got pin 5 in the home and was taken off the list."""
    old = instance(desk)
    desk.done("home", "import", "pump", "--yes")
    one_more(desk.home.data / "papers" / "pump" / "state", 5)
    desk.done("home", "remove", "pump", "--yes")
    until(lambda: not desk.home.home.desk.busy())
    desk.home.others[str(old.manuscript)] = OtherInstance(InstanceName("pump"), old.state)  # its config is still there
    return old


@pytest.mark.parametrize("how", [("home", "import", "pump", "--yes"), ("home", "add", "")])
def test_an_imported_paper_comes_back_with_the_pins_it_got_here(desk: Desk, how: tuple[str, ...]) -> None:
    """Whichever way the same manuscript is added again, as the page promises when it takes the paper off."""
    old = came_and_went(desk)
    desk.done(*(part or str(old.manuscript) for part in how))
    assert pins_of(desk) == [1, 2, 4, 5]
    paper = desk.paper("pump")
    assert paper["instance"]["name"] == "pump" and "--doc=main=본문:.::main.tex" in paper["serve_args"]


def test_pins_that_both_sides_got_are_never_dropped_in_silence(desk: Desk) -> None:
    """Somebody went back to the instance and worked there. Nothing merges the two, so a person chooses; what they did
    not choose stays in a folder the command names."""
    old = came_and_went(desk)
    one_more(old.state, 6)
    (old.state / "summary.json").write_text(json.dumps(summary(4, 2)))
    assert "limn home import pump" in desk.refused("home", "add", str(old.manuscript))
    said = desk.refused("home", "import", "pump", "--yes")
    assert "--pins home" in said and "--pins instance" in said
    assert pins_of(desk) == [1, 2, 4, 5]
    said = desk.done("home", "import", "pump", "--yes", "--pins", "instance")
    assert pins_of(desk) == [1, 2, 4, 6]
    kept = Path(said.split("are kept in ")[1].splitlines()[0])
    assert '"id": 5' in (kept / "pins.jsonl").read_text()
    again = desk.done("home", "import", "pump", "--yes", "--pins", "instance")  # as after a home that ended
    assert str(kept) in again and pins_of(desk) == [1, 2, 4, 6]


def test_the_pins_of_the_home_can_be_chosen_once_and_for_all(desk: Desk) -> None:
    """The instance's new pin stays where it is, and nothing asks about it again."""
    old = came_and_went(desk)
    one_more(old.state, 6)
    said = desk.done("home", "import", "pump", "--yes", "--pins", "home")
    assert pins_of(desk) == [1, 2, 4, 5] and "stay in %s" % old.state in said
    desk.done("home", "import", "pump", "--yes")
    desk.done("home", "remove", "pump", "--yes")
    until(lambda: not desk.home.home.desk.busy())
    desk.done("home", "add", str(old.manuscript))
    assert pins_of(desk) == [1, 2, 4, 5]


def test_an_import_broken_off_between_the_pins_and_the_list_is_undone(desk: Desk) -> None:
    """The home ended when the instance's pins were in their place and the list did not say so yet: at its next start
    the paper has its own again, and whoever asks anew chooses anew."""
    old = came_and_went(desk)
    one_more(old.state, 6)
    (old.state / "summary.json").write_text(json.dumps(summary(4, 2)))
    folders, fresh = desk.home.home.desk.folders, desk.folder / "fresh"
    shutil.copytree(old.state, fresh)
    put_arrival(folders, PaperId("pump"), fresh, "20270101-090000")
    assert pins_of(desk) == [1, 2, 4, 6]
    desk.home.home.desk.start()
    assert pins_of(desk) == [1, 2, 4, 5]
    assert "--pins home" in desk.refused("home", "import", "pump", "--yes")
    desk.done("home", "import", "pump", "--yes", "--pins", "instance")
    desk.home.home.desk.start()  # once the list names it, it stays
    assert pins_of(desk) == [1, 2, 4, 6]


@pytest.mark.parametrize("new", [True, False])
def test_a_home_that_ends_while_it_undoes_an_import_goes_on_with_that(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, new: bool
) -> None:
    """The paper is off the list again, and its server has to end before the pins can be put back."""
    old = instance(desk) if new else came_and_went(desk)
    one_more(old.state, 6)  # the stand-in server will say 3
    monkeypatch.setattr(desk.home.home.desk, "forget", lambda added, _undo: off(added))

    def off(added: Added) -> None:
        """What is done of it when the home ends."""
        before = added.before
        desk.home.home.desk.registry.change(
            lambda papers: papers.without(added.paper.id) if before is None else papers.with_paper(before)
        )
        desk.home.home.supervisor.stop(added.paper.id)

    desk.refused("home", "import", "pump", "--yes", "--pins", "instance")
    desk.home.home.desk.start()
    if new:
        assert not (desk.home.data / "papers" / "pump").exists()
    else:
        assert pins_of(desk) == [1, 2, 4, 5]


def test_an_import_the_list_has_no_room_for_changes_nothing(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither the pins of a paper that was there, nor the folders when there was none."""
    write = papers_store.atomic_write

    def full(path: Path, *rest: object, **more: object) -> None:
        """A disk that has no room for the list."""
        raise OSError(errno.ENOSPC, "No space left on device")

    old = instance(desk)
    monkeypatch.setattr(papers_store, "atomic_write", full)
    assert "No space left" in desk.refused("home", "import", "pump", "--yes")
    assert not (desk.home.data / "papers" / "pump").exists()
    monkeypatch.setattr(papers_store, "atomic_write", write)
    desk.done("home", "import", "pump", "--yes")
    one_more(desk.home.data / "papers" / "pump" / "state", 5)
    desk.done("home", "remove", "pump", "--yes")
    until(lambda: not desk.home.home.desk.busy())
    one_more(old.state, 6)
    monkeypatch.setattr(papers_store, "atomic_write", full)
    desk.refused("home", "import", "pump", "--yes", "--pins", "instance")
    assert pins_of(desk) == [1, 2, 4, 5]
    assert not list((desk.home.data / "papers" / "pump").glob("state.before-*"))


def test_a_paper_its_instance_stopped_opens_when_the_instance_is_brought_in(desk: Desk) -> None:
    """Somebody went back to the instance, and a backup brought the paper back meanwhile. What the page says to do
    about it works."""
    old = instance(desk)
    desk.done("home", "import", "pump", "--yes")
    made = desk.done("home", "backup").removeprefix("made: ").strip()
    desk.done("home", "remove", "pump", "--yes")
    until(lambda: not desk.home.home.desk.busy())
    desk.home.others[str(old.manuscript)] = OtherInstance(InstanceName("pump"), old.state)
    running = hold_exclusively(old.state / SERVE_LOCK_FILE)
    desk.done("home", "restore", made, "--paper", "pump", "--yes")
    until(lambda: desk.home.line("pump")["stopped"])
    assert "limn home import pump" in desk.home.line("pump")["error"]
    running.release()  # what the command does by stopping its unit
    desk.done("home", "import", "pump", "--yes")
    assert desk.home.line("pump")["answering"]


def test_a_second_instance_of_the_manuscript_has_to_go_first(desk: Desk) -> None:
    """To bring that one in instead would end at the first one again."""
    old = instance(desk)
    desk.home.others[str(old.manuscript)] = OtherInstance(InstanceName("twin"), desk.folder / "twin")
    said = desk.refused("home", "import", "pump", "--yes")
    assert "limn remove twin" in said and "limn home import twin" not in said


def test_the_commands_for_a_fetched_repository_end_the_matter(tmp_path: Path) -> None:
    """A paper that came with --clone: what the refusal says to type keeps that source, and an import from another one
    tells where the pins are that it passes over."""
    with (
        fake_github(tmp_path / "github") as github,
        tempfile.TemporaryDirectory(prefix="lh") as run,
        bench(tmp_path, Path(run), github_api=github.api, github=github.origin) as home,
    ):
        until(lambda: (home.data / ".home.run").exists())
        add_token(home.data, "example", TOKEN, "2027-01-01 00:00:00")
        desk = terminal(tmp_path, home)
        old = instance(desk)
        github.make(12, "example/pump", {"main.tex": (old.manuscript / "main.tex").read_text()})
        subprocess.run(["git", "init", "-q", str(old.manuscript)], check=True)
        remote = "https://github.com/example/pump.git"
        subprocess.run(["git", "-C", str(old.manuscript), "remote", "add", "origin", remote], check=True)
        desk.done("home", "import", "pump", "--yes", "--clone")
        one_more(home.data / "papers" / "pump" / "state", 5)
        one_more(old.state, 6)
        (old.state / "summary.json").write_text(json.dumps(summary(4, 2)))
        said = desk.refused("home", "import", "pump", "--yes", "--clone")
        assert "limn home import pump --clone --pins home" in said
        assert "limn home import pump --clone --pins instance" in said
        desk.done("home", "remove", "pump", "--yes")
        until(lambda: not home.home.desk.busy())
        assert "--clone --pins instance" in desk.refused("home", "import", "pump", "--yes", "--clone")
        assert "--clone --pins home" in desk.refused("home", "import", "pump", "--yes")
        state = home.data / "papers" / "pump" / "state"
        assert "kept in %s" % state in desk.done("home", "import", "pump", "--yes", "--pins", "instance")
        assert pins_of(desk) == [1, 2, 4, 5]
        desk.done("home", "remove", "pump-2", "--yes")
        until(lambda: not home.home.desk.busy())
        assert "kept in " in desk.done("home", "import", "pump", "--yes", "--clone", "--pins", "instance")
        assert pins_of(desk) == [1, 2, 4, 6]


def test_a_backup_put_back_makes_the_next_import_ask(desk: Desk) -> None:
    """The instance's pin 6 came in since the backup was made, so it is missing in the home again."""
    old = came_and_went(desk)
    desk.done("home", "import", "pump", "--yes")
    made = desk.done("home", "backup").removeprefix("made: ").strip()
    desk.done("home", "remove", "pump", "--yes")
    one_more(old.state, 6)
    (old.state / "summary.json").write_text(json.dumps(summary(4, 2)))
    desk.done("home", "import", "pump", "--yes", "--pins", "instance")
    desk.done("home", "restore", made, "--yes")
    assert pins_of(desk) == [1, 2, 4, 5]
    assert "--pins home" in desk.refused("home", "import", "pump", "--yes")
    desk.done("home", "remove", "pump", "--yes")
    until(lambda: not desk.home.home.desk.busy())
    assert "limn home import pump" in desk.refused("home", "add", str(old.manuscript))


def test_a_backup_put_back_asks_nothing_while_the_instance_is_as_it_was(desk: Desk) -> None:
    """The backup says what the instance had when it came, and it has that still."""
    instance(desk)
    desk.done("home", "import", "pump", "--yes")
    made = desk.done("home", "backup").removeprefix("made: ").strip()
    desk.done("home", "restore", made, "--yes")
    desk.done("home", "import", "pump", "--yes")


def test_an_import_waits_for_the_server_of_the_paper_that_was_just_taken_off(desk: Desk) -> None:
    """It may still write a pin."""
    came_and_went(desk)
    state = desk.home.data / "papers" / "pump" / "state"
    running = hold_exclusively(state / SERVE_LOCK_FILE)
    threading.Timer(2, running.release).start()
    desk.done("home", "import", "pump", "--yes")
    assert pins_of(desk) == [1, 2, 4, 5]


def test_a_paper_without_a_state_folder_takes_the_instance_s_pins(desk: Desk) -> None:
    """There is nothing of its own to keep; and when the import fails, nothing is left in its place."""
    old = came_and_went(desk)
    state = desk.home.data / "papers" / "pump" / "state"
    shutil.rmtree(state)
    said = (old.state / "summary.json").read_text()
    (old.state / "summary.json").write_text(json.dumps(summary(2, 1)))
    desk.refused("home", "import", "pump", "--yes")
    assert not state.exists()
    (old.state / "summary.json").write_text(said)
    desk.done("home", "import", "pump", "--yes")
    assert pins_of(desk) == [1, 2, 4]


def test_an_import_over_a_paper_that_fails_leaves_that_one_as_it_was(desk: Desk) -> None:
    """Its pins are in their place again, and it is off the list."""
    old = came_and_went(desk)
    one_more(old.state, 6)  # the stand-in server will say 3
    desk.refused("home", "import", "pump", "--yes", "--pins", "instance")
    assert pins_of(desk) == [1, 2, 4, 5]
    assert ask_home(desk.home.data, {"do": "papers"})["papers"] == []
    assert not list((desk.home.data / "papers" / "pump").glob("state.before-*"))


def test_an_instance_that_went_on_beside_its_paper_is_not_said_to_be_in(desk: Desk) -> None:
    """Its new pin is not in the home, however many the paper has."""
    old = instance(desk)
    desk.done("home", "import", "pump", "--yes")
    one_more(old.state, 5)
    (desk.home.data / "papers" / "pump" / "state" / "summary.json").write_text(json.dumps(summary(9, 1)))
    assert "limn home remove pump" in desk.refused("home", "import", "pump", "--yes")
    assert "limn home remove pump" in desk.refused("home", "import", "pump", "--yes", "--pins", "instance")
    desk.done("home", "import", "pump", "--yes", "--pins", "home")
    desk.done("home", "import", "pump", "--yes")


def test_a_fresh_repository_does_not_hide_the_pins_of_the_folder_s_paper(desk: Desk) -> None:
    """With --clone the manuscript has another source, so it would be a paper of its own."""
    came_and_went(desk)
    registry = desk.home.home.desk.registry
    registry.change(
        lambda papers: papers.with_paper(replace(papers.listed[0], source=FolderSource(desk.folder / "x", False)))
    )
    assert "--pins instance" in desk.refused("home", "import", "pump", "--yes")
    assert len(registry.now().listed) == 1
    desk.done("home", "import", "pump", "--yes", "--pins", "instance")
    assert len(registry.now().listed) == 2


def test_a_lost_count_of_one_paper_stops_no_command(desk: Desk) -> None:
    """Its server would put it right at its next start; until then the others are not to suffer."""
    instance(desk)
    desk.done("home", "import", "pump", "--yes")
    (desk.home.data / "papers" / "pump" / "state" / "pins.seq").write_text("garbage")
    assert "pump" in desk.done("home", "papers")
    assert desk.paper("pump")["last"] == 4
    state = desk.home.data / "papers" / "pump" / "state"
    (state / "pins.seq").unlink()
    (state / "pins.seq").mkdir()  # cannot be read at all
    assert "pump" in desk.done("home", "papers")
    assert desk.paper("pump")["last"] is None


def test_nothing_happens_without_a_yes(desk: Desk) -> None:
    """Where nobody can be asked, the plan is shown and nothing is stopped."""
    instance(desk)
    ran = desk.limn("home", "import", "pump")
    assert ran.returncode == 1 and "3, 1 open" in ran.stdout and "--yes" in ran.stderr
    assert started(desk) == []


@pytest.mark.parametrize(
    "line", ["EXTRA_ARGS=--tex host", "DOCS=f=그림:figs/figures.limnmap.json\nDOC_BUILDS=f=build.sh"]
)
def test_what_runs_a_manuscript_s_program_outside_a_container_stays_out(desk: Desk, line: str) -> None:
    """A home's papers are built for everybody on its list."""
    old = instance(desk, "pump", line)
    (old.manuscript / "figs").mkdir()
    (old.manuscript / "build.sh").write_text("#!/bin/sh\n")
    (old.manuscript / "build.sh").chmod(0o755)
    assert "a home cannot take it" in desk.refused("home", "import", "pump", "--yes")
    assert started(desk) == []


def test_removing_an_imported_paper_tells_of_the_pins_it_got_since(desk: Desk) -> None:
    """The instance has none of them, so going back needs a yes."""
    instance(desk)
    desk.done("home", "import", "pump", "--yes")
    (desk.home.data / "papers" / "pump" / "state" / "pins.seq").write_text("6")
    ran = desk.limn("home", "remove", "pump")
    assert ran.returncode == 1 and desk.paper("pump")
    assert "limn start pump" in desk.done("home", "remove", "pump", "--yes")


def test_settling_closes_the_old_address_and_says_what_is_left(desk: Desk) -> None:
    """The instance's config holds its ports until it is removed."""
    instance(desk)
    desk.done("home", "import", "pump", "--yes")
    assert "limn remove pump" in desk.done("home", "settle", "pump")
    assert desk.paper("pump").get("former") is None
    assert "no old address" in desk.done("home", "settle", "pump")


# ---------------------------------------------------------------- the other commands


def test_a_folder_anywhere_on_the_machine_can_be_added(desk: Desk) -> None:
    """The administrator is not held to the folders that people may choose from."""
    folder = desk.folder / "elsewhere" / "Report 7"
    folder.mkdir(parents=True)
    (folder / "main.tex").write_text(
        "\\documentclass{article}\n\\title{On pumps}\n\\begin{document}\n\\end{document}\n"
    )
    assert "added: report-7, On pumps" in desk.done("home", "add", str(folder))
    paper = desk.paper("report-7")
    assert (paper["main"], paper["added_by"]) == ("main.tex", ALICE)
    assert "already" in desk.refused("home", "add", str(folder))
    assert "report-7" in desk.done("home", "papers")


def test_a_paper_can_arrive_for_owners_only(desk: Desk) -> None:
    """A folder or an instance: nobody sees it before the others are chosen, and the list says so."""
    folder = desk.folder / "elsewhere" / "secret"
    folder.mkdir(parents=True)
    (folder / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\n\\end{document}\n")
    instance(desk)
    desk.home.add("open")
    assert "only 1 of its people" in desk.done("home", "add", str(folder), "--owners-only")
    assert "only 1 of its people" in desk.done("home", "import", "pump", "--yes", "--owners-only")
    seen = {one["id"]: one["seen_by"] for one in desk.home.get("/api/papers").json["papers"]}
    assert seen == {"secret": 1, "pump": 1, "open": None}
    assert {one["id"] for one in desk.home.get("/api/papers", BOB).json["papers"]} == {"open"}
    assert desk.done("home", "papers").count("only 1 of its people") == 2


def test_a_folder_of_several_manuscripts_needs_a_word(desk: Desk) -> None:
    """None is chosen for the administrator."""
    folder = desk.folder / "two"
    folder.mkdir()
    for name in ("a.tex", "b.tex"):
        (folder / name).write_text("\\documentclass{article}\n\\begin{document}\n\\end{document}\n")
    assert "a.tex, b.tex" in desk.refused("home", "add", str(folder))
    desk.done("home", "add", str(folder), "--main", "b.tex")
    assert desk.paper("two")["main"] == "b.tex"


def test_the_folders_people_may_choose_from(desk: Desk) -> None:
    """What is allowed is read anew at the next look."""
    more = desk.folder / "more"
    more.mkdir()
    assert str(more) in desk.done("home", "roots", "add", str(more))
    assert str(more) not in desk.done("home", "roots", "remove", str(more))
    assert "not a folder" in desk.refused("home", "roots", "add", "/")
    assert "not among" in desk.refused("home", "roots", "remove", str(more))
    assert "its own files" in desk.refused("home", "roots", "add", str(desk.home.data))
    desk.done("home", "roots", "add", str(more))
    assert "can be added" in desk.refused("home", "backup", "--to", str(desk.folder))


def test_a_token_is_never_taken_from_the_command_line(desk: Desk) -> None:
    """Every account of the machine reads a process's arguments."""
    assert desk.limn("home", "github", "add", "example", "github_pat_secret").returncode == 2
    assert "no token" in desk.refused("home", "github", "add", "example", given="two words\n")
    assert "no GitHub token yet" in desk.done("home", "github")


def test_a_github_token_is_kept_after_its_repositories_were_shown(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """What it reads can be shown to everybody on the list, so somebody has to say yes to it."""
    data = tmp_path / "data"
    data.mkdir()
    answers: list[bool] = []
    tools = CommandTools(
        lambda _name: ("lab", data), lambda _name: 0, lambda _q, yes: yes or answers[0], lambda _p: None
    )
    with fake_github(tmp_path / "github") as github, pytest.MonkeyPatch.context() as patch:
        github.make(12, "example/heat", {"main.tex": "x"})
        for more, answer, kept in (((), False, 0), ((), True, 1), (("--yes",), False, 1)):
            answers[:] = [answer]
            patch.setattr("sys.stdin", io.StringIO(TOKEN + "\n"))
            cmd_home(["github", "add", "example", *more], tools, Github(github.api))
            assert "example/heat" in capsys.readouterr().out
            assert len(read_tokens(data)) == kept


def test_when_and_where_backups_are_made(desk: Desk) -> None:
    """The folder must be there; one on the same disk is told of."""
    away = desk.folder / "away"
    assert "no such folder" in desk.refused("home", "backup", "--to", str(away))
    away.mkdir()
    said = desk.done("home", "backup", "--to", str(away), "--at", "04:30", "--keep-days", "7")
    assert "04:30" in said and "7 days" in said and "another disk" in said
    assert "--at takes" in desk.refused("home", "backup", "--at", "25:00")
    made = Path(desk.done("home", "backup").removeprefix("made: ").strip())
    assert made.parent == away and made.is_file()


def backed_up(desk: Desk) -> Path:
    """A paper with two pins, and a backup of it, before a third pin comes."""
    paper = desk.home.add("heat", BOB)
    state = desk.home.data / "papers" / paper / "state"
    (state / "pins.jsonl").write_text('{"id": 1}\n{"id": 2}\n')
    (state / "pins.seq").write_text("2")
    made = Path(desk.done("home", "backup").removeprefix("made: ").strip())
    (state / "pins.jsonl").write_text('{"id": 3}\n')
    (state / "pins.seq").write_text("3")
    return made


@pytest.mark.parametrize("running", [True, False])
def test_pins_come_back_whether_or_not_the_home_runs(desk: Desk, running: bool) -> None:
    """What was there is kept beside them, and the numbers go on."""
    archive = backed_up(desk)
    if not running:
        desk.home.close()
    assert "heat: 2 pin(s) back" in desk.done("home", "restore", str(archive), "--yes")
    state = desk.home.data / "papers" / "heat" / "state"
    assert (state / "pins.jsonl").read_text() == '{"id": 1}\n{"id": 2}\n'
    assert (state / "pins.seq").read_text().strip() == "3"
    (kept,) = state.parent.glob("state.before-*")
    assert (kept / "pins.jsonl").read_text() == '{"id": 3}\n'


def test_a_lost_list_of_people_comes_back_without_tokens(desk: Desk) -> None:
    """Who is on the list now keeps the role there."""
    archive, access = backed_up(desk), desk.home.data / "access"
    desk.home.close()
    (access / "access.json").unlink()
    (access / "people.json").write_text(
        json.dumps({"version": 1, "people": [{"login": ALICE, "name": "", "role": "owner"}]})
    )
    said = desk.done("home", "restore", str(archive), "--access", "--yes")
    assert BOB in said and "2 back" in said
    people = json.loads((access / "people.json").read_text())["people"]
    assert {row["login"]: row["role"] for row in people}[BOB] == "editor" and len(people) == 3
    assert json.loads((access / "access.json").read_text())["managed"] is True


def test_a_home_that_does_not_run_is_told_of(desk: Desk) -> None:
    """One line says so."""
    desk.home.close()
    assert "is not running" in desk.refused("home", "papers")


def test_the_home_is_named_only_when_there_are_several(desk: Desk) -> None:
    """None, one and two homes."""
    assert "no papers yet" in desk.done("home", "papers", "--home", "lab")
    (desk.config / "lab-2.env").write_text("KIND=home\nPORT=18666\nSTATE_DIR=%s\n" % (desk.folder / "none"))
    assert "--home (lab, lab-2)" in desk.refused("home", "papers")
    for config in desk.config.glob("lab*.env"):
        config.unlink()
    assert "limn home init" in desk.refused("home", "papers")
