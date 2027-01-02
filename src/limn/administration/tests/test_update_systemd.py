"""An automatic update on a machine whose systemd drops connections for a moment.

A stand-in for systemctl fails chosen calls the way systemd's own client does; nothing here reaches a real manager. The
updater's package installation and readiness check are left out, its calls to systemd and its records are the real ones.
"""

import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.administration import (
    update_fleet_service as fleet,
    update_systemd_service as systemd,
    update_transaction_service as swap,
)
from limn.administration.update_journal_store import state_dir

OLD, NEW, NOW = "0.4.79", "0.4.80", 2000
LOST = "Failed to reload daemon: Transport endpoint is not connected"
LOST_255 = "Reload daemon failed: Transport endpoint is not connected"  # the reload's words since systemd 255

# Each call is written to calls. The file fail-<verb> holds a message for each call of that verb that is to fail, an empty
# line for one that works. The calls after them work. "after:" before a message: the restart is done, its answer lost.
# "during:" before one: so it is, and systemd says for two looks that the unit is still between two states.
SYSTEMCTL = """#!/bin/sh
set -eu
cd "$HOME"
shift
verb=$1
for arg in "$@"; do last=$arg; done
name=${last#limn@}
name=${name%.service}
echo "$verb" >> calls
message=
if [ -s "fail-$verb" ]; then
    message=$(head -n 1 "fail-$verb")
    tail -n +2 "fail-$verb" > rest && mv rest "fail-$verb"
fi
case "$message" in
'' | after:* | during:*) ;;
*) echo "$message" >&2; exit 1 ;;
esac
case "$verb" in
list-units)
    for file in *.show; do echo "limn@${file%.show}.service loaded active running Limn"; done ;;
show)
    if [ -s "$name.between" ]; then
        sed 's/^ActiveState=.*/ActiveState=deactivating/' "$name.show"
        tail -n +2 "$name.between" > rest && mv rest "$name.between"
    else
        cat "$name.show"
    fi ;;
try-restart | restart)
    pid=$(($(sed -n 's/^MainPID=//p' "$name.show") + 1))
    sed -e "s/^MainPID=.*/MainPID=$pid/" -e "s/^StatusText=.*/StatusText=limn-v1 $(cat version) $pid 2000 1000 0/" \\
        "$name.show" > next && mv next "$name.show"
    case "$message" in during:*) printf '1\\n2\\n' > "$name.between" ;; esac ;;
daemon-reload) ;;
*) exit 99 ;;
esac
case "$message" in after:* | during:*) echo "${message#*:}" >&2; exit 1 ;; esac
"""


@pytest.fixture
def account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An account with two idle instances on OLD and NEW published. No pause is really waited for (pauses)."""
    for key in [key for key in os.environ if key.startswith("LIMN_")]:
        monkeypatch.delenv(key)
    for key, value in {
        "HOME": tmp_path,
        "XDG_RUNTIME_DIR": tmp_path,
        "XDG_STATE_HOME": tmp_path / "state",
        "XDG_CONFIG_HOME": tmp_path / "config",
        "LIMN_CONFIG_DIR": tmp_path,
        "LIMN_USER_UNIT_DIR": tmp_path,
        "LIMN_WAIT": "1",
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
    }.items():
        monkeypatch.setenv(key, str(value))
    for name, text in {
        "systemctl": SYSTEMCTL,
        "limn": f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m limn.cli "$@"\n',
    }.items():
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o700)
    (tmp_path / "limn@.service").write_text("# limn:generated\nEnvironment=PATH=/exact\n")
    (tmp_path / "version").write_text(OLD)
    for name, pid in (("paper", 101), ("review", 201)):
        (tmp_path / f"{name}.env").touch()
        (tmp_path / f"{name}.show").write_text(
            f"Id=limn@{name}.service\nLoadState=loaded\nActiveState=active\nSubState=running\nMainPID={pid}\n"
            f"StatusText=limn-v1 {OLD} {pid} {NOW} 1000 0\nFragmentPath={tmp_path}/limn@.service\n"
        )

    def prepare(version, current, workspace, installed, uv):
        """The wheels of both versions, without a download."""
        wheels = [workspace / f"dartwork_limn-{v}-py3-none-any.whl" for v in (current, version)]
        for wheel in wheels:
            wheel.write_bytes(wheel.name.encode())
            wheel.chmod(0o600)
        return tuple(wheels)

    monkeypatch.setattr(swap, "prepare", prepare)
    monkeypatch.setattr(swap, "latest_version", lambda: NEW)
    monkeypatch.setattr(swap, "install", lambda _tools, _wheel, version: (tmp_path / "version").write_text(version))
    monkeypatch.setattr(fleet, "_ready", lambda *_args: True)
    monkeypatch.setattr(fleet, "activity_seconds", lambda: NOW)
    monkeypatch.setattr(fleet, "time", SimpleNamespace(sleep=lambda _seconds: None, monotonic=time.monotonic))
    return tmp_path


@pytest.fixture(autouse=True)
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The seconds the updater would have waited before its further attempts, in order, instead of the waits."""
    waited: list[int] = []

    def sleep(seconds: int) -> None:
        """Write the pause down."""
        if seconds:
            waited.append(seconds)

    monkeypatch.setattr(systemd, "time", SimpleNamespace(sleep=sleep))
    return waited


def update(account: Path) -> None:
    """One scheduled run of the updater."""
    swap.run_update(state_dir(), swap.Tools(Path("/usr/bin/uv"), account / "limn", Path(sys.executable)), OLD)


def calls(account: Path, verb: str) -> int:
    """How often systemctl was asked for verb."""
    return (account / "calls").read_text().split().count(verb)


@pytest.mark.parametrize(
    ("verb", "lost"),
    [("list-units", LOST), ("show", LOST), ("daemon-reload", LOST), ("daemon-reload", LOST_255), ("try-restart", LOST)],
)
def test_an_update_goes_on_when_systemd_drops_a_connection(account: Path, verb: str, lost: str) -> None:
    """One lost connection, at whichever call, neither rolls the update back nor locks the updater."""
    (account / f"fail-{verb}").write_text(lost + "\n")
    update(account)
    assert (state_dir() / "last").read_text() == f"updated {OLD} to {NEW}"
    assert not (state_dir() / "pending.json").exists()
    assert not (state_dir() / "blocked").exists()


@pytest.mark.parametrize("lost", [LOST, LOST_255])
def test_a_rollback_goes_on_when_systemd_drops_a_connection(account: Path, lost: str) -> None:
    """The new release cannot be started, and systemd drops a connection of the rollback as well: the old release is back
    and the next release is still taken, instead of an updater that waits for a person."""
    (account / "fail-try-restart").write_text("Job for limn@paper.service failed.\n")
    (account / "fail-daemon-reload").write_text("\n" + lost + "\n")
    with pytest.raises(RuntimeError, match=f"rolled back to {OLD}"):
        update(account)
    assert not (state_dir() / "pending.json").exists()
    assert (state_dir() / "blocked").read_text() == NEW


# The release's own manager asks for a reload once before the updater does.
OUTAGES = [("daemon-reload", LOST, 5), ("daemon-reload", LOST_255, 5), ("try-restart", LOST, 4)]


@pytest.mark.parametrize(("verb", "lost", "last"), OUTAGES)
def test_an_outage_is_outwaited_to_the_fourth_attempt_and_no_further(
    account: Path, pauses: list[int], verb: str, lost: str, last: int
) -> None:
    """The fourth attempt of a call is its last, 42 seconds after the first. An outage that ends before it does not stop
    the update."""
    (account / f"fail-{verb}").write_text((lost + "\n") * (last - 1))
    update(account)
    assert (state_dir() / "last").read_text() == f"updated {OLD} to {NEW}"
    assert pauses == [2, 10, 30]


@pytest.mark.parametrize(("verb", "lost", "last"), OUTAGES)
def test_an_outage_past_the_fourth_attempt_rolls_the_update_back(
    account: Path, verb: str, lost: str, last: int
) -> None:
    """An outage that outlasts the attempts is reported with its cause, and the old release is back."""
    (account / f"fail-{verb}").write_text((lost + "\n") * last)
    with pytest.raises(RuntimeError, match=f"{verb} failed 4 times .Transport endpoint is not connected."):
        update(account)
    assert not (state_dir() / "pending.json").exists()
    assert (account / "version").read_text() == OLD


@pytest.mark.parametrize(
    "answer",
    [
        "Failed to reload daemon: Access denied",
        "Failed to connect to bus: No medium found",
        'Job failed. See "journalctl -xe" for details: Broken pipe',
        "",
    ],
)
def test_a_refusal_is_not_asked_again(account: Path, answer: str) -> None:
    """What systemd answers is the same the next time, whatever a unit's own text in it says: one call, no pause."""
    (account / "fail-list-units").write_text((answer or " ") + "\n")
    with pytest.raises(RuntimeError, match="^systemctl --user list-units failed$"):
        update(account)
    assert calls(account, "list-units") == 1


@pytest.mark.parametrize("verb", ["list-units", "show"])
def test_a_lost_connection_is_told_at_once_to_the_settings_dialog(account: Path, pauses: list[int], verb: str) -> None:
    """The dialog waits 30 seconds for its answer, less than the pauses: it gets the failure and not a silence."""
    (account / f"fail-{verb}").write_text(LOST + "\n")
    with pytest.raises(RuntimeError, match=f"^systemctl --user {verb} failed .Transport endpoint is not connected.$"):
        fleet.running_fleet(once=True)
    assert pauses == []
    (account / f"fail-{verb}").write_text(LOST + "\n")
    assert fleet.running_fleet() == {"paper": 101, "review": 201}  # the installation it approved asks again
    assert pauses == [2]


@pytest.mark.parametrize("lost", ["after:", "during:"])
def test_a_restart_that_was_taken_is_not_asked_for_twice(account: Path, lost: str) -> None:
    """systemd restarted the server and only its answer was lost: the one restart counts, also while the unit is still
    on its way, so the server is not stopped again in its first build."""
    (account / "fail-try-restart").write_text(f"{lost}{LOST}\n")
    update(account)
    assert (state_dir() / "last").read_text() == f"updated {OLD} to {NEW}"
    assert calls(account, "try-restart") == 2  # one for each instance
    assert "MainPID=102" in (account / "paper.show").read_text()


def test_a_call_that_hangs_is_asked_again_but_a_restart_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    """No answer in time to a question about units is a lost one. A restart that takes too long is the server's own
    slowness, and another restart would only begin it again."""
    asked: list[str] = []

    def hangs(command: list[str], *, timeout: float, **_options: object) -> None:
        """A systemctl that is stopped at its time limit."""
        asked.append(command[2])
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(systemd.subprocess, "run", hangs)
    with pytest.raises(RuntimeError, match=r"show failed 4 times \(no answer in 15 s\)"):
        systemd.systemctl("show")
    with pytest.raises(RuntimeError, match=r"restart failed \(no answer in 15 s\)"):
        systemd.systemctl("restart", landed=lambda: False)
    assert asked == ["show"] * 4 + ["restart"]
