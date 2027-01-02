"""The account timer, isolated package swap and interrupted rollback."""

import errno
import fcntl
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from limn.administration import (
    update_fleet_service as fleet,
    update_schedule_service as schedule,
    update_transaction_service as swap,
)
from limn.administration.update_journal_parse import Pending, journal_entry, read_pending, settled_result
from limn.administration.update_journal_store import account_lock, state_dir


@pytest.fixture
def fake_account(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("LIMN_USER_UNIT_DIR", raising=False)
    state = state_dir()
    log = []

    def prepare(version, current, workspace, installed, uv):
        result = []
        for v in [current, version]:
            wheel = workspace / f"dartwork_limn-{v}-py3-none-any.whl"
            wheel.write_bytes(v.encode())
            wheel.chmod(0o600)
            result.append(wheel)
        return tuple(result)

    monkeypatch.setattr(fleet, "_ready", lambda name, pid, version, binary: True)
    monkeypatch.setattr(swap, "prepare", prepare)
    monkeypatch.setattr(swap, "latest_version", lambda: "0.4.80")
    monkeypatch.setattr(swap, "idle_fleet", lambda v: {"paper": 123, "review": 456})
    monkeypatch.setattr(
        swap, "install", lambda tools, wheel, version: log.append(("install", version, wheel.read_text()))
    )
    monkeypatch.setattr(swap, "refresh_unit", lambda tools: log.append("refresh"))
    monkeypatch.setattr(
        swap, "restart_fleet", lambda names, version, *, binary, recovery=False: log.append((names, version, recovery))
    )
    (tmp_path / "limn").touch()
    tools = swap.Tools(Path("/usr/bin/uv"), tmp_path / "limn", Path(sys.executable).resolve())
    return state, tools, log


def test_success_keeps_verified_candidate_and_does_not_touch_stopped_units(fake_account):
    state, tools, log = fake_account
    swap.run_update(state, tools, "0.4.79")
    assert log == [("install", "0.4.80", "0.4.80"), "refresh", (["paper", "review"], "0.4.80", False)]
    assert not (state / "pending.json").exists()
    assert (state / "installed" / "sha256").stat().st_mode & 0o777 == 0o600
    assert len(list((state / "installed").glob("*.whl"))) == 1
    assert (state / "last").read_text().startswith("updated")


def test_recheck_changes_while_preparing(fake_account, monkeypatch):
    state, tools, log = fake_account
    snapshots = iter([{"paper": 123}, {"paper": 789}])
    monkeypatch.setattr(swap, "idle_fleet", lambda v: next(snapshots))
    with pytest.raises(RuntimeError, match="changed"):
        swap.run_update(state, tools, "0.4.79")
    assert log == []
    assert not (state / "pending.json").exists()
    assert len(list((state / "installed").glob("*.whl"))) == 1


def test_rollback_restores_old_unit_and_quarantines_candidate(fake_account, monkeypatch):
    state, tools, log = fake_account
    unit = schedule.user_units() / "limn@.service"
    unit.parent.mkdir(parents=True)
    old = "# limn:generated\nEnvironment=PATH=/exact"
    unit.write_text(old)
    monkeypatch.setattr(swap, "reload_units", lambda: None)

    def restart(names, version, *, binary, recovery=False):
        assert binary == tools.limn
        if not recovery:
            unit.write_text("# limn:generated\nbad")
            raise RuntimeError("second failed")
        assert unit.read_text() == old
        log.append(("restored", names, version))

    monkeypatch.setattr(swap, "restart_fleet", restart)
    with pytest.raises(RuntimeError, match="rolled back"):
        swap.run_update(state, tools, "0.4.79")
    assert log[-2:] == [("install", "0.4.79", "0.4.79"), ("restored", ["paper", "review"], "0.4.79")]
    assert not (state / "pending.json").exists()
    log.clear()
    swap.run_update(state, tools, "0.4.79")
    assert not log and "quarantined" in (state / "last").read_text()


def test_interruption_then_offline_recovery(fake_account, monkeypatch):
    state, tools, log = fake_account

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(swap, "restart_fleet", interrupt)
        with pytest.raises(KeyboardInterrupt):
            swap.run_update(state, tools, "0.4.79")
    monkeypatch.setattr(swap, "latest_version", lambda: pytest.fail("network during rollback"))
    monkeypatch.setattr(fleet, "_ready", lambda *args: pytest.fail("preflight during rollback"))
    swap.run_update(state, tools, "0.4.79")
    assert log[-1] == (["paper", "review"], "0.4.79", True)
    assert not (state / "pending.json").exists()


def test_corrupt_rollback_never_installs_and_stops_retries(fake_account, monkeypatch):
    state, tools, log = fake_account

    def fail(*args, **kwargs):
        next((state / "installed").glob("*0.4.79*.whl")).write_bytes(b"changed")
        raise RuntimeError("failed")

    monkeypatch.setattr(swap, "restart_fleet", fail)
    with pytest.raises(RuntimeError, match="recovery failed"):
        swap.run_update(state, tools, "0.4.79")
    assert (state / "pending.json").is_file()
    log.clear()
    with pytest.raises(RuntimeError, match="manual"):
        swap.recover(state, tools)
    assert not log


@pytest.mark.parametrize(
    "fault",
    [subprocess.CalledProcessError(2, ["/usr/bin/uv", "tool"]), subprocess.TimeoutExpired(["/usr/bin/uv"], 180)],
)
def test_a_recovery_uv_could_not_make_is_made_by_the_next_check(fake_account, monkeypatch, fault):
    """A full disk or a killed uv once ended the recovery for good, with the account's servers down."""
    state, tools, log = fake_account

    def broken(*args):
        """uv replaces nothing now."""
        raise fault

    with monkeypatch.context() as patch:
        patch.setattr(swap, "install", broken)
        with pytest.raises(RuntimeError, match=r"0\.4\.79 is not back yet \(uv .*the next check tries again"):
            swap.run_update(state, tools, "0.4.79")
    assert "/usr/bin" not in (state / "last").read_text() and not log
    swap.run_update(state, tools, "0.4.79")
    assert log == [("install", "0.4.79", "0.4.79"), (["paper", "review"], "0.4.79", True)]
    assert not (state / "pending.json").exists()


def test_a_recovery_that_failed_for_good_says_what_to_do(fake_account, monkeypatch, capsys):
    """The status names every command of the way back, for the instances that were running."""
    state, tools, _ = fake_account

    def fail(*args, **kwargs):
        """No server comes back, on either version."""
        raise RuntimeError("no server")

    monkeypatch.setattr(swap, "restart_fleet", fail)
    with pytest.raises(RuntimeError, match="recovery failed"):
        swap.run_update(state, tools, "0.4.79")
    schedule._status(state, "0.4.79")
    said = capsys.readouterr().out
    for step in ("limn@v0.4.79; limn start paper; limn start review;", f"mv {state} {state}.failed"):
        assert step in said


@pytest.mark.skipif(sys.platform != "linux", reason="Linux user timer")
def test_an_update_cut_off_by_a_power_failure_is_recovered_at_the_start_of_systemd(fake_account, monkeypatch):
    """The servers were down until the timer's next hour. An account that enabled the timer before gets the unit by a check."""
    state, tools, _ = fake_account
    schedule.private_dir(state)
    calls = []
    monkeypatch.setattr(schedule, "_systemctl", lambda *args: calls.append(args) or "enabled")
    monkeypatch.setattr(schedule, "reload_units", lambda: calls.append("reload"))
    monkeypatch.setattr(swap, "latest_version", lambda: "0.4.79")
    schedule._run(state, tools, "0.4.79")
    unit = schedule.user_units() / schedule.RECOVERY
    text = unit.read_text()
    assert f"ConditionPathExists={state}/pending.json\n" in text and "WantedBy=default.target" in text
    assert f'"{state}/runner.pyz"' in text
    assert calls[-2:] == ["reload", ("enable", schedule.RECOVERY)]
    (unit.parent / "default.target.wants").mkdir()
    (unit.parent / "default.target.wants" / unit.name).symlink_to(unit)
    calls.clear()
    schedule._run(state, tools, "0.4.79")
    assert calls == [("is-enabled", schedule.TIMER)]


def test_a_check_during_a_manual_update_is_no_failure(fake_account, monkeypatch, capsys):
    """The timer's unit was failed with a traceback when somebody ran `limn update` at that minute."""
    state, tools, _ = fake_account
    monkeypatch.setattr(sys, "argv", ["runner.pyz", str(tools.limn), str(tools.uv)])
    monkeypatch.setattr(os, "execv", lambda *args: pytest.fail("checked beside another update"))
    with account_lock(state):
        schedule.scheduled()
    assert "the next check comes within an hour" in capsys.readouterr().out


def test_the_recovery_unit_looks_for_no_release(fake_account, monkeypatch):
    """The timer's check may finish the cut-off update first. The recovery unit then ends, and does not go on to a check
    of its own, which an account that turned the updates off would find failed."""
    state, tools, _ = fake_account
    schedule.private_dir(state)
    unit = schedule.recovery_unit(tools, state)
    [name] = re.findall(r"^Environment=(LIMN_\w+)=1$", unit, re.MULTILINE)
    assert name not in schedule._units(tools, state)[schedule.SERVICE]
    monkeypatch.setenv(name, "1")
    monkeypatch.setattr(sys, "argv", ["runner.pyz", str(tools.limn), str(tools.uv)])
    monkeypatch.setattr(os, "execv", lambda *args: pytest.fail("checked for a release"))
    schedule.scheduled()


def test_a_check_without_a_limn_command_says_how_to_get_it_back(fake_account, monkeypatch):
    """The Python the tool was made with was removed: each hour left a traceback that names no cause and no way out."""
    state, tools, _ = fake_account
    schedule.private_dir(state)
    monkeypatch.setattr(sys, "argv", ["runner.pyz", str(tools.limn.parent / "gone"), str(tools.uv)])
    with pytest.raises(SystemExit, match=r"gone does not run .*uv tool install --force git\+https://github.com/"):
        schedule.scheduled()


def test_lock_and_unsafe_state(fake_account, tmp_path):
    state, _, _ = fake_account
    with account_lock(state), pytest.raises(RuntimeError, match="another"), account_lock(state):
        pytest.fail("nested update")
    (state / "blocked").symlink_to(tmp_path / "other")
    with pytest.raises(RuntimeError, match="unsafe"):
        swap.run_update(state, fake_account[1], "0.4.79")
    assert not (tmp_path / "other").exists()


@pytest.mark.parametrize("value", ["{}", "[]", '{"names":["../../test"]}', "not json"])
def test_invalid_pending_is_not_a_command(value):
    with pytest.raises(ValueError):
        read_pending(value)


@pytest.mark.parametrize("phase", ["installing", "recovering", "failed"])
def test_a_journal_of_an_earlier_release_is_read_and_written_as_it_was(phase):
    """An update may be cut off in one release and recovered by the next, or by an older one put back by hand."""
    fields = dict(previous="0.9.3", candidate="0.9.4", digest="a" * 64, names=["paper"], template=True, phase=phase)
    entry = read_pending(json.dumps(fields))
    assert entry == Pending(**fields)
    assert json.loads(journal_entry(entry)) == fields


@pytest.mark.parametrize("begun", [["../x"], ["a", "a"], "a", [1]])
def test_the_servers_a_return_has_begun_with_are_on_record(begun):
    """They are names of instances like the others, and nothing else gets through."""
    entry = Pending("0.9.3", "0.9.4", "a" * 64, ["a", "b"], True, "deferring", ("b", "c"))
    text = journal_entry(entry)
    assert read_pending(text) == entry
    with pytest.raises(ValueError):
        read_pending(json.dumps({**json.loads(text), "begun": begun}))


@pytest.mark.parametrize("raw", ["", "{", "[]", '{"status":"preparing"}'])
def test_a_record_that_is_not_of_this_installation_is_not_settled(raw):
    """Nobody approved it, or the file cannot be read: there is nothing to write."""
    assert settled_result(raw, "0.9.4", "busy", 9) is None


@pytest.mark.parametrize("status", ["busy", "failed", "rolled_back", "applied"])
def test_only_an_installation_still_under_way_is_settled(status):
    """The record of an earlier approval of the same release stays as it was told, its time included."""
    told = {"version": "0.9.4", "status": status, "at": 1}
    under_way = {**told, "status": "preparing"}
    assert settled_result(json.dumps(told), "0.9.4", "busy", 9) is None
    assert settled_result(json.dumps(under_way), "0.9.5", "busy", 9) is None
    assert json.loads(settled_result(json.dumps(under_way), "0.9.4", "busy", 9)) == {**told, "status": "busy", "at": 9}


def test_cli_help_never_writes_or_calls_systemd(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "limn", "auto-update", "--help"],
        env={**os.environ, "XDG_STATE_HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert all(s in result.stdout for s in ["enable", "disable", "check", "status"])
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform != "linux", reason="Linux user timer")
def test_enable_twice_disable_and_check_do_not_change_the_fleet(fake_account, monkeypatch, capsys):
    state, tools, log = fake_account
    calls = []
    monkeypatch.setattr(schedule, "_tools", lambda binary: tools)
    monkeypatch.setattr(schedule, "_systemctl", lambda *args: calls.append(args) or "ActiveState=active")
    monkeypatch.setattr(schedule, "reload_units", lambda: None)
    monkeypatch.setattr(schedule, "verify_installed", lambda *args: None)
    monkeypatch.setattr(schedule, "latest_version", lambda: "0.4.80")
    monkeypatch.setattr(schedule, "idle_fleet", lambda version: {"paper": 123})

    def cmd(action):
        assert schedule.cmd_auto_update([action], tools.limn, "0.4.79") == 0

    cmd("check")
    assert not state.exists() and not calls
    cmd("enable")
    timer = schedule.user_units() / schedule.TIMER
    service = schedule.user_units() / schedule.SERVICE
    first = timer.read_bytes(), service.read_bytes()
    cmd("enable")
    assert first == (timer.read_bytes(), service.read_bytes())
    assert b"OnCalendar=hourly" in first[0] and b"Persistent=true" in first[0]
    assert b"runner.pyz" in first[1] and b"UMask=0077" in first[1]
    cmd("status")
    cmd("disable")
    assert "ActiveState=active" in capsys.readouterr().out
    assert calls[-1] == ("disable", "--now", schedule.TIMER)
    assert not log


@pytest.mark.parametrize("name", [schedule.TIMER, schedule.RECOVERY])
@pytest.mark.parametrize("symlink", [False, True])
@pytest.mark.skipif(sys.platform != "linux", reason="Linux user timer")
def test_never_replaces_a_foreign_unit(fake_account, monkeypatch, symlink, name, tmp_path):
    """A unit of the person's own under one of the updater's names is kept, and nothing is written beside it."""
    _, tools, _ = fake_account
    monkeypatch.setattr(schedule, "_tools", lambda binary: tools)
    monkeypatch.setattr(schedule, "verify_installed", lambda *args: None)
    monkeypatch.setattr(schedule, "_systemctl", lambda *args: pytest.fail("unexpected systemctl"))
    timer = schedule.user_units() / name
    timer.parent.mkdir(parents=True)
    if symlink:
        timer.symlink_to(tmp_path / "other")
    else:
        timer.write_text("mine")
        timer.chmod(0o600)
    with pytest.raises(RuntimeError):
        schedule.cmd_auto_update(["enable"], tools.limn, "0.4.79")
    assert not (schedule.user_units() / schedule.SERVICE).exists()
    assert timer.is_symlink() if symlink else timer.read_text() == "mine"


def test_offline_launcher_runs_without_installed_cli(fake_account, monkeypatch, tmp_path):
    state, tools, _ = fake_account

    def forced_exit(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(swap, "restart_fleet", forced_exit)
    monkeypatch.setattr(swap, "idle_fleet", lambda version: {})
    with pytest.raises(KeyboardInterrupt):
        swap.run_update(state, tools, "0.4.79")
    schedule.write_runner(state)
    tools.limn.unlink()
    uv = tmp_path / "uv"
    uv.write_text("""#!/bin/sh
set -eu
case " $* " in
  *" --offline "*" --no-index "*"0.4.79-py3-none-any.whl "*) ;;
  *) exit 55 ;;
esac
printf '#!/bin/sh\\necho limn 0.4.79\\n' > "$HOME/limn"
chmod 700 "$HOME/limn"
""")
    uv.chmod(0o700)
    result = subprocess.run(
        [tools.python, "-I", state / "runner.pyz", tools.limn, uv],
        env={"HOME": str(tmp_path), "XDG_STATE_HOME": str(state.parents[1]), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "rolled back" in result.stdout and not (state / "pending.json").exists()
    assert (state / "blocked").read_text() == "0.4.80"


def test_no_live_update_when_not_newer(fake_account, monkeypatch):
    state, tools, log = fake_account
    swap.run_update(state, tools, "0.4.80")
    swap.run_update(state, tools, "0.5.0")
    assert not log
    assert (state / "last").read_text() == "up to date (0.5.0)"


def test_busy_is_a_normal_deferral_even_at_the_last_check(fake_account, monkeypatch, capsys):
    state, tools, log = fake_account
    schedule.private_dir(state)
    monkeypatch.setattr(schedule, "_systemctl", lambda *args: "enabled")
    monkeypatch.setattr(schedule, "reload_units", lambda: None)

    def busy(version):
        raise schedule.FleetDeferred("paper: busy")

    monkeypatch.setattr(schedule, "idle_fleet", busy)
    monkeypatch.setattr(schedule, "latest_version", lambda: "0.4.80")
    monkeypatch.setattr(schedule, "verify_installed", lambda *args: None)
    schedule._check(state, tools, "0.4.79")
    assert "Deferred: paper: busy" in capsys.readouterr().out

    def first(version):
        monkeypatch.setattr(swap, "idle_fleet", busy)
        return {"paper": 123}

    monkeypatch.setattr(swap, "idle_fleet", first)
    schedule._run(state, tools, "0.4.79")
    assert (state / "last").read_text() == "deferred: paper: busy"
    assert not log and not (state / "pending.json").exists()
    assert not (state / "installed" / "dartwork_limn-0.4.80-py3-none-any.whl").exists()


def test_manual_update_respects_timer_lock_and_interrupted_swap(fake_account):
    from limn.administration.update_journal_store import manual_update_lock

    state, _, _ = fake_account
    with manual_update_lock():
        assert not state.exists()
    with account_lock(state), pytest.raises(RuntimeError, match="another"), manual_update_lock():
        pytest.fail("manual update during auto-update")
    schedule.write(state / "pending.json", "{}")
    with pytest.raises(RuntimeError, match="pending"), manual_update_lock():
        pytest.fail("manual update during recovery")


def test_a_dollar_sign_is_doubled_in_the_arguments_of_a_unit_and_not_in_its_program(tmp_path):
    """systemd expands $ in the arguments only: `systemd-analyze verify` finds no program at a path with $$."""
    tools = swap.Tools(tmp_path / "$u" / "uv", tmp_path / "$l" / "limn", tmp_path / "$p" / "python")
    lines = [
        next(line for line in unit.splitlines() if line.startswith("ExecStart="))
        for unit in (schedule._units(tools, tmp_path / "$s")[schedule.SERVICE], schedule.viewer_unit(tools, tmp_path))
    ]
    assert lines == [
        f'ExecStart="{tmp_path}/$p/python" "-I" "{tmp_path}/$$s/runner.pyz" "{tmp_path}/$$l/limn" "{tmp_path}/$$u/uv"',
        f'ExecStart="{tmp_path}/$l/limn" auto-update _viewer',
    ]


@pytest.mark.parametrize("name", ['q"', "q'", "q\\"])
def test_a_program_systemd_cannot_start_gets_no_unit(tmp_path, name):
    """It takes no executable whose path has a quote or a backslash, so the timer would fail every hour."""
    tools = swap.Tools(tmp_path / "uv", tmp_path / "limn", tmp_path / name / "python")
    with pytest.raises(ValueError, match="cannot start"):
        schedule._units(tools, tmp_path)


def test_two_manual_updates_exclude_each_other_without_the_timer(fake_account, monkeypatch, tmp_path):
    """One would restart servers while the other replaces their package. No update folder is made for that."""
    from limn.administration.update_journal_store import UpdateInProgress, manual_update_lock

    state, _, _ = fake_account
    monkeypatch.delenv("LIMN_CONFIG_DIR", raising=False)
    (tmp_path / "config" / "limn").mkdir(parents=True)
    with manual_update_lock(), pytest.raises(UpdateInProgress), manual_update_lock():
        pytest.fail("second manual update during the first")
    with manual_update_lock():
        assert not state.exists()


def test_a_manual_update_goes_on_where_the_config_folder_takes_no_locks(fake_account, monkeypatch, tmp_path):
    """Some network file systems have none. Such an account could otherwise never update."""
    from limn.administration.update_journal_store import manual_update_lock

    def without_locks(_file, _operation):
        """fcntl.flock on such a file system."""
        raise OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))

    monkeypatch.delenv("LIMN_CONFIG_DIR", raising=False)
    (tmp_path / "config" / "limn").mkdir(parents=True)
    monkeypatch.setattr(fcntl, "flock", without_locks)
    with manual_update_lock():
        pass


def test_readiness_failure_prevents_swap_and_is_reported_by_check(fake_account, monkeypatch):
    state, tools, log = fake_account
    attempts = []

    def ready(name, pid, version, binary):
        assert binary == tools.limn
        attempts.append((name, pid, version))
        return name == "paper"

    monkeypatch.setattr(fleet, "_ready", ready)
    monkeypatch.setattr(schedule, "latest_version", swap.latest_version)
    monkeypatch.setattr(schedule, "verify_installed", lambda *args: None)
    monkeypatch.setattr(schedule, "idle_fleet", swap.idle_fleet)
    for action in (schedule._check, swap.run_update):
        with pytest.raises(RuntimeError, match="review.*readiness"):
            action(state, tools, "0.4.79")
        assert attempts == [("paper", 123, "0.4.79"), ("review", 456, "0.4.79")]
        attempts.clear()
        assert not log and not (state / "pending.json").exists()


@pytest.mark.parametrize("scenario", ["ok", "restart_error", "in_use", "changed", "busy", "revoked"])
@pytest.mark.parametrize("owners", [("alice",), ("bob", "alice")])
def test_viewer_uses_the_real_swap_and_offline_recovery(fake_account, monkeypatch, scenario, owners):
    """An approved installation ends as the scheduled one does. One that meets somebody at work after the package was
    replaced is told as busy, as one that met them before, and can be approved again."""
    from limn.administration import update_viewer_service as viewer

    state, tools, log = fake_account
    targets = {"paper": os.getpid(), "review": 456}
    people = state / "people.json"
    monkeypatch.setattr(viewer, "running_fleet", lambda **_options: targets)
    monkeypatch.setattr(viewer, "systemctl", lambda *args, **_options: "enabled")
    monkeypatch.setattr(viewer, "release_commit", lambda *args: "a" * 40)
    monkeypatch.setattr(viewer, "reload_units", lambda: None)
    with account_lock(state):
        viewer.configure(state, tools, ["paper", "tailscale", *owners])
    people.write_text('{"people":[{"login":"alice","role":"owner","name":"Alice"}]}')
    grant = viewer.grant_for(state, "tailscale", "alice")
    job = viewer.propose(state, grant, "0.4.79", "0.4.80", people)
    viewer.submit(state, job, 0)
    prepare = swap.prepare

    def stage(*args, expected_commit):
        assert expected_commit == job.commit
        wheels = prepare(*args)
        if scenario == "changed":
            monkeypatch.setattr(swap, "latest_version", lambda: "0.4.81")
        if scenario == "revoked":
            people.write_text('{"people":[]}')
        if scenario == "busy":

            def defer(*args):
                raise fleet.FleetDeferred("recent", 42)

            monkeypatch.setattr(swap, "idle_fleet", defer)
        return wheels

    def restart(names, version, *, binary, recovery=False, window=None):
        log.append((names, version, recovery))
        if not recovery:
            assert window.pid == os.getpid()
            if scenario == "restart_error":
                raise RuntimeError("test restart error")
            if scenario == "in_use":
                raise fleet.FleetDeferred("review: used in the last 15 minutes", 42)

    monkeypatch.setattr(swap, "idle_fleet", lambda version, window: targets)
    monkeypatch.setattr(swap, "prepare", stage)
    monkeypatch.setattr(swap, "restart_fleet", restart)
    monkeypatch.setattr(swap, "live_names", lambda: list(targets))
    monkeypatch.setattr(swap, "return_fleet", lambda names, version, **_how: log.append((names, version, "returned")))
    with account_lock(state):
        if scenario in ("changed", "restart_error", "revoked"):
            with pytest.raises(RuntimeError):
                viewer.execute(state, tools, "0.4.79")
        else:
            viewer.execute(state, tools, "0.4.79")
    result = viewer.outcome(state, grant, people)
    assert not (state / "pending.json").exists()
    if scenario == "restart_error":
        assert result["status"] == "rolled_back"
        assert log[-1] == (["paper", "review"], "0.4.79", True)
        assert (state / "blocked").read_text() == "0.4.80"
    elif scenario == "in_use":
        assert result["status"] == "busy" and 40 <= result["retry"] <= 42
        assert log[-1] == (["paper", "review"], "0.4.79", "returned")
        assert not (state / "blocked").exists() and not (state / "viewer-job").read_text()
        assert viewer.propose(state, grant, "0.4.79", "0.4.80", people).ticket != job.ticket
    elif scenario == "ok":
        assert result["status"] == "updated"
        assert log[-1] == (["paper", "review"], "0.4.80", False)
    else:
        assert not log
        assert result["status"] == ("busy" if scenario == "busy" else "failed")
