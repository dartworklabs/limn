"""An automatic update that ends at any point, and what the next runs make of it.

The process is ended before and after every one of its effects on the account, one point after the other and none left out,
and once more at every point of the recovery that follows, wherever the first end leaves something new. The effects are the real records of the updater; only uv, the unit's
template and the servers are stand-ins, which keep what a machine keeps through a power failure.
"""

import os
import sys
from pathlib import Path

import pytest

from limn.administration import update_transaction_service as swap
from limn.administration.update_artifacts_parse import wheel_name
from limn.administration.update_journal_store import owned, private_dir, read, state_dir

OLD, NEW = "0.4.79", "0.4.80"
NAMES = ["paper", "review"]


class Cut(BaseException):
    """The process is gone: no handler of the updater sees this."""


class Machine:
    """What is installed and what each server runs, with a counter that ends the process at a chosen effect."""

    def __init__(self, state: Path) -> None:
        """One account on OLD with both servers up."""
        self.state, self.installed, self.servers = state, OLD, dict.fromkeys(NAMES, OLD)
        self.at, self.cut = 0, 0

    def point(self) -> None:
        """One more place to end at."""
        self.at += 1
        if self.at == self.cut:
            raise Cut

    def around(self, effect):
        """The effect, with a place to end at before it and one after it."""

        def step(*args, **kwargs):
            """Do it unless the process ends here."""
            self.point()
            result = effect(*args, **kwargs)
            self.point()
            return result

        return step

    def install(self, _tools, wheel, version) -> None:
        """uv takes the old version away before it places the new one."""
        assert wheel.read_text() == version
        self.installed = ""
        self.point()
        self.installed = version

    def restart(self, names, version, *, binary, recovery=False, spare=False) -> None:
        """One server after the other goes down and comes back on what is installed."""
        for name in names:
            self.servers[name] = ""
            self.point()
            assert self.installed == version
            self.servers[name] = version
            self.point()

    def left(self) -> tuple:
        """All that outlives the process, which is all the next run can go by."""
        files = sorted(path for path in self.state.rglob("*") if path.is_file())
        return self.installed, *self.servers.items(), *((path.name, path.read_bytes()) for path in files)

    def run(self, cut=0) -> bool:
        """One scheduled run, ended at the given place; whether it got to its end. Later runs are told apart by the journal."""
        self.at, self.cut = 0, cut
        tools = swap.Tools(Path("/usr/bin/uv"), self.state / "limn", Path(sys.executable))
        try:
            swap.run_update(self.state, tools, self.installed or OLD)
        except Cut:
            return False
        return True


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A new machine for each history, over the updater's real records."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("LIMN_USER_UNIT_DIR", raising=False)
    monkeypatch.setattr(os, "fsync", lambda _file: None)  # hundreds of accounts; no power fails here
    write, finish_dir = swap.write, swap.sync_dir

    def prepare(version, current, workspace, installed, uv):
        """The packages of both versions, without a download."""
        wheels = [workspace / wheel_name(v) for v in (current, version)]
        for wheel, v in zip(wheels, (current, version), strict=True):
            wheel.write_bytes(v.encode())
            wheel.chmod(0o600)
        return tuple(wheels)

    def fresh(number: str) -> Machine:
        """An account of its own."""
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / number))
        private_dir(state_dir())
        (state_dir() / "limn").touch()
        made = Machine(state_dir())
        monkeypatch.setattr(swap, "write", made.around(write))
        monkeypatch.setattr(swap, "sync_dir", made.around(finish_dir))
        monkeypatch.setattr(swap, "install", made.around(made.install))
        monkeypatch.setattr(swap, "refresh_unit", made.around(lambda _tools: None))
        monkeypatch.setattr(swap, "restart_fleet", made.restart)
        return made

    monkeypatch.setattr(swap, "prepare", prepare)
    monkeypatch.setattr(swap, "latest_version", lambda: NEW)
    monkeypatch.setattr(swap, "idle_fleet", lambda _version: dict.fromkeys(NAMES, 1))
    monkeypatch.setattr(swap, "preflight_fleet", lambda *_args, **_kwargs: None)
    return fresh


def agrees(machine: Machine, history: tuple[int, ...]) -> None:
    """One version everywhere, no journal left, a last result that is true of that version, and its package,
    which the next update goes back to. A cut right after the journal is removed leaves the other package beside it."""
    kept = [path.name for path in (machine.state / "installed").glob("*.whl")]
    assert machine.installed in (OLD, NEW), history
    assert set(machine.servers.values()) == {machine.installed}, history
    assert not owned(machine.state / "pending.json"), history
    told = {
        OLD: (f"rolled back to {OLD}; quarantined {NEW}", f"quarantined {NEW} after failed update"),
        NEW: (f"updated {OLD} to {NEW}", f"up to date ({NEW})"),
    }
    assert read(machine.state / "last") in told[machine.installed], history
    assert wheel_name(machine.installed) in kept, history


def test_every_place_an_update_can_end_at_leads_back_to_one_version(machine):
    """Two more runs, the recovery and the check after it, end with every server on the installed version. Also when the
    recovery itself is ended, at each of its own places."""
    seen = set()
    whole = machine("whole")
    assert whole.run()
    agrees(whole, ())
    assert whole.installed == NEW and whole.at > 20
    for first in range(1, whole.at + 1):
        once = machine(f"{first}")
        assert not once.run(first)
        if once.left() in seen:  # what follows would be the same again
            continue
        seen.add(once.left())
        assert once.run() and once.run()
        agrees(once, (first,))
        second = 1
        while True:  # the recovery has as many places as it reaches from there
            twice = machine(f"{first}-{second}")
            assert not twice.run(first)
            if twice.run(second):
                break
            assert twice.run() and twice.run()
            agrees(twice, (first, second))
            second += 1
        assert second > 1
