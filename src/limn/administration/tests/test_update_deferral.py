"""An automatic update that meets somebody at work after the new release was installed.

Nothing is wrong with the release then: it is taken back and tried again by a later check. The updater's transaction, its
choice of the servers to restart and its records are the real ones. The user's systemd and uv are a model in this process,
on a clock of its own, which keeps what a machine keeps when the updater is killed or the power fails.
"""

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.administration import (
    update_fleet_service as fleet,
    update_schedule_service as schedule,
    update_transaction_service as swap,
    update_viewer_service as viewer,
)
from limn.administration.update_artifacts_parse import wheel_name
from limn.administration.update_journal_parse import Pending, read_pending
from limn.administration.update_journal_store import owned, private_dir, read, state_dir, write

OLD, NEW = "0.4.79", "0.4.80"


class Cut(BaseException):
    """The updater's process is gone: none of its handlers sees this."""


@dataclass
class Server:
    """One instance: the release its process runs ("" when none runs) and when somebody last used it."""

    pid: int = 0
    runs: str = ""
    used: int = 0
    starts: int = 0
    stopped: bool = False
    speaks: int = 0  # when its process first tells systemd of itself


class Account:
    """One user's systemd, uv tool and visitors. Each effect of the updater is a place where a run can be cut."""

    def __init__(self, home: Path, names: str) -> None:
        """All servers run OLD and nobody has used them for a while."""
        self.home, self.state = home, state_dir()
        self.clock, self.pids, self.installed = 10_000, 100, OLD
        self.servers: dict[str, Server] = {}
        for name in names:
            self.pids += 1
            self.servers[name] = Server(self.pids, OLD, self.clock - 1000)
            (home / f"{name}.env").touch()
        self.on: dict[str, Callable[[], None]] = {}  # what people do once an event of the update has come
        self.visited = ""  # the instance somebody has open now
        self.working = False  # whether that one has a request under way at every look
        self.faults: dict[str, str] = {}  # the instances that fail on NEW, and how
        self.lost: dict[str, str] = {}  # those that fail when they are started on OLD again, and how
        self.slow = 0  # the seconds from the start of a process to its first word
        self.at, self.cut = 0, 0

    def point(self) -> None:
        """One more place to end at."""
        self.at += 1
        if self.at == self.cut:
            raise Cut

    def around(self, effect: Callable[..., object]) -> Callable[..., object]:
        """The effect, with a place to end at before it and one after it."""

        def step(*args: object, **kwargs: object) -> object:
            """Do it unless the process ends here."""
            self.point()
            result = effect(*args, **kwargs)
            self.point()
            return result

        return step

    def open(self, name: str) -> None:
        """Somebody opens the instance and stays."""
        self.visited = name

    def stop(self, name: str) -> None:
        """Somebody runs `limn stop`."""
        self.servers[name] = Server(stopped=True)

    def add(self, name: str) -> None:
        """Somebody runs `limn start` for an instance that was not running."""
        (self.home / f"{name}.env").touch()
        self.servers[name] = Server()
        self.start(name)

    def happened(self, event: str) -> None:
        """Let people do, once, what they do at this event."""
        self.on.pop(event, lambda: None)()

    def install(self, _tools: swap.Tools, wheel: Path, version: str) -> None:
        """uv takes the old release away before it places the other one."""
        assert wheel.read_text() == version
        self.happened(f"replacing {self.installed}")
        self.installed = ""
        self.point()
        self.installed = version
        self.clock += 3
        self.happened(f"installed {version}")

    def fault(self, name: str, version: str) -> str | None:
        """What is wrong with the instance on that release. One that was not started since the account was made is well."""
        return (self.faults if version == NEW else self.lost).get(name)

    def ready(self, name: str, _pid: int, version: str, _limn: Path) -> bool:
        """The local request for the version, which a server may refuse."""
        if self.servers[name].starts and self.fault(name, version) == "http":
            raise RuntimeError(f"{name}: local readiness check refused (HTTP 401)")
        return True

    def start(self, name: str) -> None:
        """A process of what is installed takes the place of the one that ran. Its start counts as use."""
        server = self.servers[name]
        self.pids += 1
        fault = self.fault(name, self.installed)
        runs = OLD if fault == "version" else self.installed
        up = bool(self.installed) and fault != "down"
        server.pid, server.runs, server.used = (self.pids, runs, self.clock) if up else (0, "", self.clock)
        server.starts, server.stopped, server.speaks = server.starts + 1, False, self.clock + self.slow
        self.happened(f"started {name}")

    def systemctl(self, verb: str, *args: str, **_how: object) -> str:
        """The answers of the user's manager."""
        self.clock += 1
        name = args[-1].removeprefix("limn@").removesuffix(".service")
        if verb == "list-units":
            return "".join(f"limn@{unit}.service loaded active running Limn\n" for unit in self.servers)
        server = self.servers[name]
        if verb in ("restart", "try-restart"):
            self.point()
            if self.faults.get(name) == "systemd" and verb == "try-restart":
                raise RuntimeError("systemctl --user try-restart failed")
            if verb == "restart" or server.pid:
                self.start(name)
            self.point()
            return ""
        assert verb == "show"
        if name == self.visited:
            server.used = self.clock
        busy = int(name == self.visited and self.working)
        speaks = server.pid and self.clock >= server.speaks
        signal = f"limn-v1 {server.runs} {server.pid} {self.clock} {server.used} {busy}" if speaks else ""
        state = (
            ("active", "running") if server.pid else ("inactive", "dead") if server.stopped else ("failed", "failed")
        )
        return (
            f"Id=limn@{name}.service\nLoadState=loaded\nActiveState={state[0]}\nSubState={state[1]}\n"
            f"MainPID={server.pid}\nJob=\nStatusText={signal}\nFragmentPath={self.home}/limn@.service\n"
        )

    def check(self, cut: int = 0) -> bool:
        """The timer's check, ended at the given place. Whether it got to its end."""
        self.at, self.cut = 0, cut
        tools = swap.Tools(Path("/usr/bin/uv"), self.home / "limn", Path(sys.executable))
        try:
            schedule._run(self.state, tools, self.installed or OLD)
        except Cut:
            return False
        finally:
            self.cut = 0
        return True

    def an_hour_later(self) -> None:
        """The visitor has left, and the next check is due."""
        self.visited, self.on = "", {}
        self.clock += 3600

    def power_fails(self) -> None:
        """Every server starts again with what is installed, before the updater looks at anything."""
        self.visited = ""
        for name in [name for name, server in self.servers.items() if not server.stopped]:
            self.start(name)

    def versions(self) -> dict[str, str]:
        """What each server runs that was not stopped by a person."""
        return {name: server.runs for name, server in self.servers.items() if not server.stopped}

    def starts(self) -> dict[str, int]:
        """How often each server was started since the account was made."""
        return {name: server.starts for name, server in self.servers.items()}


@pytest.fixture
def account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Account]:
    """Make an account of the named servers for each history."""
    for key in [key for key in os.environ if key.startswith("LIMN_")]:
        monkeypatch.delenv(key)
    monkeypatch.setattr(os, "fsync", lambda _file: None)  # many accounts, and no power fails here
    write_file, sync = swap.write, swap.sync_dir
    made: list[Account] = []

    def prepare(version: str, current: str, workspace: Path, *_tools: Path, **_approved: str) -> tuple[Path, ...]:
        """The packages of both releases, without a download."""
        wheels = [workspace / wheel_name(v) for v in (current, version)]
        for wheel, v in zip(wheels, (current, version), strict=True):
            wheel.write_bytes(v.encode())
            wheel.chmod(0o600)
        return tuple(wheels)

    def make(names: str = "abc") -> Account:
        """A new account in a folder of its own."""
        home = tmp_path / str(len(made))
        home.mkdir()
        for key in ("LIMN_CONFIG_DIR", "LIMN_USER_UNIT_DIR", "XDG_CONFIG_HOME"):
            monkeypatch.setenv(key, str(home))
        monkeypatch.setenv("XDG_STATE_HOME", str(home / "state"))
        (home / "limn").touch()
        (home / "limn@.service").write_text("# limn:generated\n")
        private_dir(state_dir())
        new = Account(home, names)
        made.append(new)
        clock = SimpleNamespace(monotonic=lambda: new.clock, sleep=lambda s: setattr(new, "clock", new.clock + s))
        monkeypatch.setattr(fleet, "time", clock)
        monkeypatch.setattr(fleet, "systemctl", new.systemctl)
        monkeypatch.setattr(fleet, "_ready", new.ready)
        monkeypatch.setattr(swap, "write", new.around(write_file))
        monkeypatch.setattr(swap, "sync_dir", new.around(sync))
        monkeypatch.setattr(swap, "install", new.around(new.install))
        return new

    monkeypatch.setattr(swap, "prepare", prepare)
    monkeypatch.setattr(swap, "latest_version", lambda: NEW)
    monkeypatch.setattr(swap, "refresh_unit", lambda _tools: None)
    monkeypatch.setattr(swap, "reload_units", lambda: None)
    monkeypatch.setattr(schedule, "_systemctl", lambda *_args: "enabled")
    monkeypatch.setattr(schedule, "_install_recovery", lambda *_args: None)
    return make


def phase(account: Account) -> str:
    """What the journal says of an unfinished replacement, "" without one."""
    raw = read(account.state / "pending.json")
    return read_pending(raw).phase if raw else ""


def assert_taken_back(account: Account) -> None:
    """Every server runs what is installed, the old release. Nothing is left to recover, and NEW is not skipped."""
    assert account.installed == OLD
    assert set(account.versions().values()) == {OLD}
    assert not owned(account.state / "pending.json")
    assert not read(account.state / "blocked")
    assert owned(account.state / "installed" / wheel_name(OLD))


def assert_the_next_check_updates(account: Account) -> None:
    """Once nobody uses the servers, the same release is installed on all of them."""
    account.an_hour_later()
    assert account.check()
    assert account.installed == NEW
    assert set(account.versions().values()) == {NEW}
    assert read(account.state / "last") == f"updated {OLD} to {NEW}"


@pytest.mark.parametrize("working", [False, True])
def test_a_server_opened_during_the_installation_only_postpones_the_update(account, capsys, working):
    """No server was restarted yet: the old package comes back and no server notices anything."""
    limn = account("a")
    limn.on[f"installed {NEW}"] = lambda: limn.open("a")
    limn.working = working
    assert limn.check()
    assert_taken_back(limn)
    assert not owned(limn.state / "installed" / wheel_name(NEW))
    assert limn.starts() == {"a": 0}
    reason = "busy" if working else "used in the last 15 minutes"
    said = f"deferred: a: {reason} while {NEW} was being installed; back on {OLD}"
    assert read(limn.state / "last") == said
    assert capsys.readouterr().out == said + "\n"
    assert_the_next_check_updates(limn)


@pytest.mark.parametrize("working", [False, True])
def test_only_the_servers_already_on_the_new_release_go_back(account, working):
    """The third server is opened while the others restart. It keeps its process, and with it what its user is doing."""
    limn = account("abc")
    limn.on["started b"] = lambda: limn.open("c")
    limn.working = working
    pid = limn.servers["c"].pid
    assert limn.check()
    assert_taken_back(limn)
    assert limn.starts() == {"a": 2, "b": 2, "c": 0}
    assert limn.servers["c"].pid == pid
    assert_the_next_check_updates(limn)


def test_a_server_that_systemd_restarted_in_between_goes_back_as_well(account):
    """It ended while b restarted and came up on the new release. It would go on with files of the old one."""
    limn = account("abc")
    limn.on["started b"] = lambda: limn.start("c")
    assert limn.check()
    assert_taken_back(limn)
    assert limn.starts() == {"a": 2, "b": 2, "c": 2}


@pytest.mark.parametrize("slow", [0, 40])
def test_an_instance_started_during_the_installation_goes_back_as_well(account, slow):
    """It is not on record and came up on the new release. Left there, it would stop every later check, which finds that
    it does not run what is installed. It may not have said a word yet when the update comes to look."""
    limn = account("ab")
    limn.slow = slow
    limn.on[f"installed {NEW}"] = lambda: limn.add("c")
    assert limn.check()
    assert_taken_back(limn)
    assert limn.starts() == {"a": 0, "b": 0, "c": 2}
    assert_the_next_check_updates(limn)


def test_a_server_restarted_by_hand_during_the_installation_only_postpones_the_update(account):
    """Its new process has not said a word yet. Somebody is at work there; the release has done nothing wrong."""
    limn = account("ab")
    limn.slow = 40
    limn.on[f"installed {NEW}"] = lambda: limn.start("b")
    assert limn.check()
    assert_taken_back(limn)
    assert limn.starts() == {"a": 0, "b": 2}
    assert_the_next_check_updates(limn)


@pytest.mark.parametrize("on_old", [False, True])
def test_an_instance_that_did_not_start_during_the_installation_is_not_the_releases_fault(account, on_old):
    """Somebody started it and it did not come up, perhaps because uv had no package in place just then. It gets one more
    start on the old release. When it does not come up there either, that must not end the return as failed."""
    limn = account("ab")
    limn.faults = {"c": "down"}
    limn.lost = {"c": "down"} if on_old else {}
    limn.on[f"installed {NEW}"] = lambda: limn.add("c")
    assert limn.check()
    assert limn.installed == OLD and limn.starts() == {"a": 0, "b": 0, "c": 2}
    assert limn.versions() == {"a": OLD, "b": OLD, "c": "" if on_old else OLD}
    assert not owned(limn.state / "pending.json") and not read(limn.state / "blocked")


@pytest.mark.parametrize("power", [False, True])
def test_an_instance_started_at_the_last_moment_comes_back_after_a_cut(account, power):
    """Somebody starts one more just before uv takes the new package away. No record names it, and when the power fails
    then, no server comes up by itself."""

    def history(cut: int = 0) -> Account:
        """One account whose first check ends at this place."""
        limn = account("ab")
        limn.on["started a"] = lambda: limn.open("b")
        limn.on[f"replacing {NEW}"] = lambda: limn.add("c")
        assert limn.check(cut) == (not cut)
        if cut and power:
            limn.power_fails()
        return limn

    whole = history()
    assert_taken_back(whole)
    places = [cut for cut in range(1, whole.at + 1) if phase(history(cut)) == "deferring"]
    assert len(places) > 10
    nothing = 0
    for cut in places:
        limn = history(cut)
        nothing += limn.installed == "" and "c" in limn.servers
        assert limn.check()
        assert_taken_back(limn)
        assert_the_next_check_updates(limn)
    assert nothing == 1


def test_the_old_package_is_back_before_systemd_is_asked_for_anything(account, monkeypatch):
    """After a power failure systemd may not answer for a while. The package must not wait for it: without one no server
    starts, whoever starts it."""
    limn = account("ab")
    limn.on["started a"] = lambda: limn.open("b")

    def systemctl(verb: str, *args: str, **how: object) -> str:
        """The user's manager, which is not there while the new package is taken back."""
        assert phase(limn) != "deferring" or limn.installed == OLD
        return limn.systemctl(verb, *args, **how)

    monkeypatch.setattr(fleet, "systemctl", systemctl)
    assert limn.check()
    assert_taken_back(limn)


def test_an_instance_stopped_during_the_installation_stays_stopped(account):
    """Nobody asked for it to run again."""
    limn = account("abc")
    limn.on["started a"] = lambda: (limn.stop("c"), limn.open("b"))
    assert limn.check()
    assert_taken_back(limn)
    assert limn.starts() == {"a": 2, "b": 0, "c": 0}
    assert_the_next_check_updates(limn)


@pytest.mark.parametrize("fault", ["down", "version", "http", "systemd"])
def test_a_release_that_fails_is_still_taken_back_everywhere_and_skipped(account, fault):
    """Somebody has the last server open, but it is the second one that does not come up: that is the release's fault."""
    limn = account("abc")
    limn.on["started a"] = lambda: limn.open("c")
    limn.faults = {"b": fault}
    with pytest.raises(RuntimeError, match=rf"rolled back to {OLD} after {NEW} failed \(restart of b failed"):
        limn.check()
    assert limn.installed == OLD and set(limn.versions().values()) == {OLD}
    assert limn.starts()["c"] == 1
    assert read(limn.state / "blocked") == NEW
    limn.an_hour_later()
    assert limn.check()
    assert limn.installed == OLD
    assert read(limn.state / "last") == f"quarantined {NEW} after failed update"


def test_a_failed_release_is_skipped_also_when_its_recovery_is_cut_off(account):
    """Somebody has a server open meanwhile. The journal of a failure must not be read as one of a postponement."""

    def history(cut: int = 0) -> Account:
        """One account on which the second server does not come up, and the first check ends at this place."""
        limn = account("abc")
        limn.faults = {"b": "http"}
        limn.on["started a"] = lambda: limn.open("c")
        if cut:
            assert not limn.check(cut)
        return limn

    whole = history()
    with pytest.raises(RuntimeError, match="rolled back"):
        whole.check()
    places = [cut for cut in range(1, whole.at + 1) if phase(history(cut)) == "recovering"]
    assert len(places) > 10
    for cut in places:
        limn = history(cut)
        assert limn.check()
        assert limn.installed == OLD and set(limn.versions().values()) == {OLD}
        assert read(limn.state / "blocked") == NEW, cut


@pytest.mark.parametrize("power", [False, True])
def test_a_return_that_is_cut_off_is_finished_without_skipping_the_release(account, power):
    """The updater is killed, or the power fails, at each of its effects from the moment it has put the postponement on
    record, and once more at each effect of the run that follows. The server in use is never restarted unless the power
    took it down."""

    def history(*cuts: int) -> Account:
        """One account whose first checks end at these places. Somebody starts one more instance meanwhile."""
        limn = account("ac")
        limn.on["started a"] = lambda: (limn.add("d"), limn.open("c"))
        for cut in cuts:
            assert not limn.check(cut)
            if power:
                limn.power_fails()
        return limn

    def finished(limn: Account) -> None:
        """What the two checks after the last cut make of it."""
        seen = limn.servers["c"].pid
        assert limn.check()
        if not power:
            assert limn.servers["c"].pid == seen and limn.servers["c"].starts == 0
        assert_taken_back(limn)
        assert_the_next_check_updates(limn)

    whole = history()
    assert whole.check()
    places = [cut for cut in range(1, whole.at + 1) if phase(history(cut)) == "deferring"]
    assert len(places) > 10
    assert places == list(range(places[0], places[-1] + 1))
    for first in places:
        finished(history(first))
        again = history(first)
        assert again.check()
        for second in range(1, again.at + 1):
            finished(history(first, second))


@pytest.mark.parametrize("fault", ["down", "http"])
@pytest.mark.parametrize("lost", ["a", "d"])
def test_a_server_that_cannot_go_back_waits_for_a_person(account, lost, fault):
    """That the update was only postponed does not excuse a server that stays down on the old release or does not answer.
    It may be one on record, or one that somebody started during the installation. The run that saw it may be cut off at
    any place after that, and the next one must not take the server for one that was left alone."""

    def history(cut: int = 0) -> Account:
        """One account that loses this server on the way back, and whose first check ends at this place."""
        limn = account("abc")
        limn.on["started b"] = lambda: (limn.add("d"), limn.open("c"))
        limn.lost = {lost: fault}
        if cut:
            assert not limn.check(cut)
        return limn

    def given_up(limn: Account) -> None:
        """The run ends for good, with everything else back and the steps for a person."""
        with pytest.raises(RuntimeError, match=rf"recovery failed for {lost} .*limn start {lost}\b"):
            limn.check()
        assert phase(limn) == "failed" and limn.installed == OLD
        assert {name: runs for name, runs in limn.versions().items() if name != lost} == dict.fromkeys(
            {*"abcd"} - {lost}, OLD
        )
        assert limn.starts()["c"] == 0

    whole = history()
    given_up(whole)
    places = [cut for cut in range(1, whole.at + 1) if phase(history(cut)) == "deferring"]
    assert len(places) > 10
    for cut in places:
        given_up(history(cut))


def test_a_release_that_ends_by_itself_is_not_excused_by_a_visitor(account):
    """The first server came up on the new release and then broke down for good. Another one is in use when its turn comes,
    but that is not what is wrong."""
    limn = account("abc")

    def breaks() -> None:
        """systemd has given a up, and somebody opens c."""
        limn.servers["a"].pid = 0
        limn.open("c")

    limn.on["started b"] = breaks
    with pytest.raises(RuntimeError, match=rf"rolled back to {OLD} after {NEW} failed \(a: "):
        limn.check()
    assert limn.installed == OLD and set(limn.versions().values()) == {OLD}
    assert read(limn.state / "blocked") == NEW


def test_a_server_stopped_by_a_person_is_not_held_against_the_release(account):
    """It had come up on the new release. The visitor of another server is the only reason to go back."""
    limn = account("abc")
    limn.on["started b"] = lambda: (limn.stop("a"), limn.open("c"))
    assert limn.check()
    assert_taken_back(limn)
    assert limn.starts() == {"a": 0, "b": 2, "c": 0}


@pytest.mark.parametrize("cut", [False, True])
def test_the_first_instance_of_an_account_gets_the_old_unit_file(account, monkeypatch, cut):
    """There was none when the update began: the new release wrote one, and somebody started an instance with it. systemd
    has to read the old one again, also when the run that wrote it ended before that."""
    limn = account("")
    template = limn.home / "limn@.service"
    template.unlink()
    read_by_systemd = [""]

    def reload() -> None:
        """systemd reads the file."""
        read_by_systemd[0] = template.read_text()

    def refresh(_tools: swap.Tools) -> None:
        """The installed release writes its own and has it read, and finds nothing to do when it is there already."""
        text = f"# limn:generated\n{limn.installed}\n"
        if not template.exists() or template.read_text() != text:
            template.write_text(text)
            limn.happened(f"refreshed {limn.installed}")
            reload()

    def killed() -> None:
        """The updater ends between the two."""
        raise Cut

    monkeypatch.setattr(swap, "refresh_unit", refresh)
    monkeypatch.setattr(swap, "reload_units", reload)
    limn.on[f"refreshed {NEW}"] = lambda: limn.add("a")
    if cut:
        limn.on[f"refreshed {OLD}"] = killed
        assert not limn.check()
        assert read_by_systemd == [f"# limn:generated\n{NEW}\n"]
    assert limn.check()
    assert_taken_back(limn)
    assert read_by_systemd == [template.read_text()] == [f"# limn:generated\n{OLD}\n"]
    assert_the_next_check_updates(limn)


def test_an_old_package_that_uv_could_not_put_back_is_put_back_by_the_next_check(account, monkeypatch):
    """A full disk while the update is taken back: the next check still knows that the release did nothing wrong."""
    limn = account("abc")
    limn.on["started b"] = lambda: limn.open("c")
    install = swap.install

    def full(tools: swap.Tools, wheel: Path, version: str) -> None:
        """uv has no room for the old release now."""
        if version == OLD:
            raise subprocess.CalledProcessError(2, ["/usr/bin/uv", "tool"])
        install(tools, wheel, version)

    with monkeypatch.context() as patch:
        patch.setattr(swap, "install", full)
        with pytest.raises(RuntimeError, match=f"{OLD} is not back yet"):
            limn.check()
    assert phase(limn) == "deferring"
    assert limn.check()
    assert_taken_back(limn)
    assert limn.starts() == {"a": 2, "b": 2, "c": 0}
    assert read(limn.state / "last") == f"deferred {NEW}: a server was in use; back on {OLD}"
    assert_the_next_check_updates(limn)


def test_the_independent_program_finishes_a_postponed_update(account, tmp_path):
    """After a power failure the archive outside the package takes the release back, without a limn command, and knows
    from the journal alone that the release is not to be skipped. No server runs yet."""
    limn = account("")
    wheel = limn.state / "installed" / wheel_name(OLD)
    private_dir(wheel.parent)
    write(wheel, OLD)
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    write(limn.state / "pending.json", json.dumps(asdict(Pending(OLD, NEW, digest, [], True, "deferring"))))
    write(limn.state / "old-unit", "# limn:generated\n")
    schedule.write_runner(limn.state)
    programs = {
        "uv": f'printf \'#!/bin/sh\\necho limn {OLD}\\n\' > "$HOME/limn" && chmod 700 "$HOME/limn"',
        "systemctl": 'echo "$2" >> "$HOME/asked"',
    }
    for name, body in programs.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o700)
    (limn.home / "limn").unlink()
    result = subprocess.run(
        [sys.executable, "-I", limn.state / "runner.pyz", limn.home / "limn", tmp_path / "uv"],
        env={
            "HOME": str(limn.home),
            "XDG_STATE_HOME": str(limn.home / "state"),
            "LIMN_USER_UNIT_DIR": str(limn.home),
            "PATH": f"{tmp_path}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"deferred {NEW}: a server was in use; back on {OLD}\n"
    assert (limn.home / "asked").read_text().split() == ["daemon-reload", "list-units"]
    assert not owned(limn.state / "pending.json") and not read(limn.state / "blocked")


class Owner:
    """A person who may approve an update in the settings of the first server, and looks there for how it ended."""

    def __init__(self, limn: Account, monkeypatch: pytest.MonkeyPatch) -> None:
        """The operator has given the permission."""
        self.limn = limn
        self.tools = swap.Tools(limn.home / "uv", limn.home / "limn", Path(sys.executable))
        monkeypatch.setattr(
            viewer, "systemctl", lambda verb, *_args, **_how: "inactive" if verb == "show" else "enabled"
        )
        monkeypatch.setattr(viewer, "reload_units", lambda: None)
        monkeypatch.setattr(viewer, "release_commit", lambda *_args: "a" * 40)
        viewer.configure(limn.state, self.tools, ["a", "local", "alice"])

    def approve(self, cut: int = 0) -> bool:
        """Approve NEW in the settings of a, which is the server that answers here. The installation ends at the given
        place. Whether it got to its end, also when that was a failure."""
        limn = self.limn
        limn.servers["a"].pid = os.getpid()
        grant = viewer.grant_for(limn.state, "local", "alice")
        assert grant
        viewer.submit(limn.state, viewer.propose(limn.state, grant, OLD, NEW, limn.home), 0)
        limn.at, limn.cut = 0, cut
        try:
            viewer.execute(limn.state, self.tools, OLD)
        except Cut:
            return False
        except RuntimeError:
            return True
        finally:
            limn.cut = 0
        return True

    def told(self) -> object:
        """How the settings say that the approved installation went."""
        grant = viewer.grant_for(self.limn.state, "local", "alice")
        assert grant
        return viewer.outcome(self.limn.state, grant, self.limn.home)["status"]


def test_an_approval_that_was_cut_off_keeps_its_result(account, monkeypatch):
    """The run that finishes the return says that it was postponed. What later checks do is not about this approval."""

    def history(cut: int = 0) -> tuple[Account, Owner]:
        """One account on which an approved installation meets a visitor, and ends at this place."""
        limn = account("ab")
        limn.on["started a"] = lambda: limn.open("b")
        owner = Owner(limn, monkeypatch)
        assert owner.approve(cut) == (not cut)
        return limn, owner

    whole, owner = history()
    assert owner.told() == "busy"
    first = next(cut for cut in range(1, whole.at + 1) if phase(history(cut)[0]) == "deferring")
    assert whole.at - first > 10
    for cut in range(first, whole.at + 1):
        limn, owner = history(cut)
        if phase(limn):
            assert owner.told() == "preparing"
            assert limn.check()
        assert_taken_back(limn)
        assert owner.told() == "busy", cut
        assert limn.check() and read(limn.state / "last").startswith("deferred: ")
        assert owner.told() == "busy"
        assert_the_next_check_updates(limn)
        assert owner.told() == "busy"


@pytest.mark.parametrize(("release", "ends"), [("good", "busy"), ("bad", "rolled_back")])
def test_an_approval_waits_for_the_old_package_to_be_back(account, monkeypatch, release, ends):
    """A full disk while the old release is put back: the recovery is due, so nothing has failed for good yet."""
    limn = account("ab")
    limn.on["started a"] = lambda: limn.open("b")
    limn.faults = {"a": "http"} if release == "bad" else {}
    owner = Owner(limn, monkeypatch)
    install = swap.install

    def full(tools: swap.Tools, wheel: Path, version: str) -> None:
        """uv has no room for the old release now."""
        if version == OLD:
            raise subprocess.CalledProcessError(2, ["/usr/bin/uv", "tool"])
        install(tools, wheel, version)

    with monkeypatch.context() as patch:
        patch.setattr(swap, "install", full)
        assert owner.approve()
    assert owner.told() == "preparing"
    assert limn.check()
    assert owner.told() == ends


def test_an_approval_that_ends_early_is_not_told_as_an_earlier_postponement(account, monkeypatch):
    """One approval was postponed, and the account's last result still says so. The next one is killed while its package is
    prepared."""
    limn = account("ab")
    limn.on[f"installed {NEW}"] = lambda: limn.open("b")
    owner = Owner(limn, monkeypatch)
    assert owner.approve() and owner.told() == "busy"
    assert read(limn.state / "last").startswith(f"deferred {NEW}: ")
    limn.an_hour_later()
    assert not owner.approve(cut=1)
    assert phase(limn) == ""
    assert owner.told() == "failed"


def test_an_instance_started_during_an_approved_installation_only_postpones_it(account, monkeypatch):
    """It came up on the new release. Left there, it would stop every later update of the account."""
    limn = account("ab")
    limn.on[f"installed {NEW}"] = lambda: limn.add("c")
    owner = Owner(limn, monkeypatch)
    assert owner.approve()
    assert owner.told() == "busy"
    assert_taken_back(limn)
    assert limn.starts() == {"a": 0, "b": 0, "c": 2}
    assert_the_next_check_updates(limn)


def test_a_return_that_fails_after_a_cut_is_not_told_as_a_postponement(account, monkeypatch):
    """Everything was back but the record when the updater was killed. The run that ends it finds a server that does not
    answer any more."""

    def history(cut: int = 0) -> tuple[Account, Owner]:
        """One account on which an approved installation meets a visitor, and ends at this place."""
        limn = account("ab")
        limn.on["started a"] = lambda: limn.open("b")
        owner = Owner(limn, monkeypatch)
        owner.approve(cut)
        return limn, owner

    last = max(cut for cut in range(1, history()[0].at + 1) if phase(history(cut)[0]) == "deferring")
    limn, owner = history(last)
    assert limn.versions() == {"a": OLD, "b": OLD}
    limn.lost = {"a": "http"}
    with pytest.raises(RuntimeError, match="recovery failed for a "):
        limn.check()
    assert owner.told() == "failed"


@pytest.mark.parametrize(("release", "ends"), [("good", "updated"), ("bad", "rolled_back"), ("unprepared", "failed")])
def test_later_checks_do_not_change_how_an_approval_ended(account, monkeypatch, release, ends):
    """Its process was killed once all was done but to say so, or before anything was. An hour later the timer's own check
    of the same release, or of the next one, meets somebody at work: that is not the end of the approved one."""
    limn = account("ab")
    limn.faults = {"a": "http"} if release == "bad" else {}
    owner = Owner(limn, monkeypatch)
    if release == "unprepared":
        assert not owner.approve(cut=1)
    else:
        told = viewer._record
        with monkeypatch.context() as patch:
            patch.setattr(viewer, "_record", lambda *args: told(*args) if args[2] in ("queued", "preparing") else None)
            assert owner.approve()
    assert not phase(limn)
    assert owner.told() == ends
    limn.faults = {}
    if release != "unprepared":
        monkeypatch.setattr(swap, "latest_version", lambda: "0.4.81")
    limn.an_hour_later()
    limn.on["started a"] = lambda: limn.open("b")
    assert limn.check()
    assert read(limn.state / "last").startswith("deferred: b: used in the last 15 minutes while ")
    assert owner.told() == ends
    limn.an_hour_later()
    assert limn.check() and read(limn.state / "last").startswith("updated ")
    assert owner.told() == ends


@pytest.mark.parametrize("checks", [1, 2])
def test_the_settings_see_the_end_that_comes_while_they_look(account, monkeypatch, checks):
    """The recovery ends between two looks at the account's files, and the next check may write over what told of it. An
    answer of "failed" would end the dialog's waiting."""
    limn = account("ab")
    limn.on["started a"] = lambda: limn.open("b")
    owner = Owner(limn, monkeypatch)
    install = swap.install

    def killed(tools: swap.Tools, wheel: Path, version: str) -> None:
        """The updater ends before the old package is back."""
        if version == OLD:
            raise Cut
        install(tools, wheel, version)

    with monkeypatch.context() as patch:
        patch.setattr(swap, "install", killed)
        assert not owner.approve()
    assert owner.told() == "preparing"
    look = viewer.cut_off

    def meanwhile(state: Path, version: str) -> str:
        """The timer comes first."""
        for _ in range(checks):
            assert limn.check()
        return look(state, version)

    monkeypatch.setattr(viewer, "cut_off", meanwhile)
    assert owner.told() == "busy"
