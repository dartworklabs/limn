"""The account updater refuses ambiguous service state and certifies the actual replacement."""

import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest
from hypothesis import given, strategies as st

from limn.administration import update_fleet_service
from limn.administration.update_fleet_service import (
    FleetDeferred,
    idle_fleet,
    restart_fleet,
    return_fleet,
    still_idle,
)
from limn.administration.update_signal_parse import Busy, Idle, InvalidSignal, Recent, StaleSignal, parse_signal
from limn.platform.readiness import start_readiness

SYSTEMCTL = """#!/bin/sh
set -eu
[ "$1" = --user ] || exit 99
cd "$HOME"
asked=
for arg in "$@"; do
    last=$arg
    case "$arg" in --property=*) asked=$(echo "${arg#*=}" | tr , '|') ;; esac
done
case "$2" in
list-units)
    [ "$last" = 'limn@*.service' ] || exit 99
    for file in *.show; do
        [ -f "$file" ] || continue
        printf 'limn@%s.service loaded active running Limn\\n' "${file%.show}"
    done ;;
show)
    name=${last#limn@}
    grep -E "^($asked)=" "${name%.service}.show" ;;
try-restart|restart)
    name=${last#limn@}
    name=${name%.service}
    echo "$2 $name" >> restarts
    mv "$name.next" "$name.show" ;;
daemon-reload) exit 0 ;;
*) exit 99 ;;
esac
"""

# Young CI machines have less than fifteen minutes of uptime. Keep test activity on its own time line.
NOW = 2000


@pytest.fixture
def account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run the installed shell adapter with an isolated user manager and no real systemd changes."""
    for key in list(os.environ):
        if key.startswith("LIMN_"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(update_fleet_service, "activity_seconds", lambda: NOW)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("LIMN_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("LIMN_USER_UNIT_DIR", str(tmp_path))
    monkeypatch.setenv("LIMN_WAIT", "1")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    (tmp_path / "systemctl").write_text(SYSTEMCTL)
    (tmp_path / "systemctl").chmod(0o700)
    (tmp_path / "limn").write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m limn.cli "$@"\n')
    (tmp_path / "limn").chmod(0o700)
    (tmp_path / "limn@.service").write_text("# limn:generated\n")
    return tmp_path


def unit(
    directory: Path,
    name: str,
    *,
    pid: int = 101,
    state: str = "active",
    signal: str | None = None,
    version: str = "1.0.0",
    job: str = "",
    after: bool = False,
) -> None:
    """Stage the current or next unit state, independently of which configs are present."""
    if signal is None:
        signal = f"limn-v1 {version} {pid} {NOW} {NOW - 1000} 0"
    substate = {"active": "running", "auto-restart": "auto-restart"}.get(state, "dead")
    state = "activating" if state == "auto-restart" else state
    path = directory / f"{name}.{'next' if after else 'show'}"
    path.write_text(
        f"Id=limn@{name}.service\nLoadState=loaded\nActiveState={state}\nSubState={substate}\n"
        f"MainPID={pid}\nJob={job}\nStatusText={signal}\nFragmentPath={directory}/limn@.service\n"
    )
    (directory / f"{name}.env").touch()


@given(st.text())
def test_signal_never_crashes_on_arbitrary_status_text(text: str) -> None:
    """Unrelated and malformed service messages never pass through as usable activity data."""
    assert isinstance(parse_signal(text, pid=1, now=2000), (InvalidSignal, StaleSignal, Idle, Busy, Recent))


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ("2000 1100 0", Idle),
        ("2000 1101 0", Recent),
        ("2000 0 1", Busy),
        ("1980 1000 0", Idle),
        ("1979 0 0", StaleSignal),
        ("2001 0 0", InvalidSignal),
        ("2000 2001 0", InvalidSignal),
        ("2000 0 2", InvalidSignal),
        ("2000 0 0 extra", InvalidSignal),
        ("2000 0 0\n", InvalidSignal),
        ("9" * 5000 + " 0 0", InvalidSignal),
    ],
)
def test_idle_and_freshness_boundaries(data: str, expected: type) -> None:
    """Only a complete recent heartbeat with at least fifteen minutes of inactivity is idle."""
    assert isinstance(parse_signal(f"limn-v1 1.0.0 1 {data}", pid=1, now=2000), expected)


def test_idle_fleet_excludes_stopped_units(account: Path) -> None:
    """An empty account and stopped instances never acquire restart targets."""
    assert idle_fleet("1.0.0") == {}
    unit(account, "stopped", state="inactive", pid=0, signal="")
    unit(account, "paper")
    assert idle_fleet("1.0.0") == {"paper": 101}


@pytest.mark.parametrize(
    "field", ["Id", "LoadState", "ActiveState", "SubState", "MainPID", "StatusText", "FragmentPath"]
)
def test_an_incomplete_status_defers_account(account: Path, field: str) -> None:
    """Every field but the job must be told: nothing is concluded from a status that leaves one out."""
    unit(account, "paper")
    status = account / "paper.show"
    lines = status.read_text().splitlines(keepends=True)
    status.write_text("".join(line for line in lines if not line.startswith(f"{field}=")))
    with pytest.raises(RuntimeError, match="^paper: cannot confirm loaded unit$"):
        idle_fleet("1.0.0")


def test_a_job_told_twice_defers_account(account: Path) -> None:
    """The job may be left out, but not be told in two ways."""
    unit(account, "paper")
    with (account / "paper.show").open("a") as status:
        status.write("Job=77\n")
    with pytest.raises(RuntimeError, match="^paper: malformed systemd status$"):
        idle_fleet("1.0.0")


@pytest.mark.parametrize("state", ["failed", "activating", "deactivating", "reloading", "unknown"])
def test_uncertain_unit_defers_account(account: Path, state: str) -> None:
    """One unresolved unit blocks an otherwise idle shared installation."""
    unit(account, "a")
    unit(account, "b", state=state)
    with pytest.raises(RuntimeError, match="b"):
        idle_fleet("1.0.0")


@pytest.mark.parametrize("problem", ["busy", "recent", "pid", "version", "stale", "missing", "config", "foreign"])
def test_cannot_omit_a_live_instance(account: Path, problem: str) -> None:
    """Discovery starts from systemd, including live units missing a local configuration."""
    unit(account, "paper")
    signals = {
        "busy": f"limn-v1 1.0.0 101 {NOW} 0 1",
        "recent": f"limn-v1 1.0.0 101 {NOW} {NOW} 0",
        "pid": f"limn-v1 1.0.0 102 {NOW} 0 0",
        "version": f"limn-v1 1.1.0 101 {NOW} 0 0",
        "stale": f"limn-v1 1.0.0 101 {NOW - 25} 0 0",
        "missing": "",
    }
    unit(account, "other", signal=signals.get(problem))
    if problem == "config":
        (account / "other.env").unlink()
    if problem == "foreign":
        (account / "limn@.service").write_text("# manual\n")
    with pytest.raises(RuntimeError) as failure:
        idle_fleet("1.0.0")
    assert isinstance(failure.value, FleetDeferred) == (problem in {"busy", "recent"})


def test_restart_checks_activity_again(account: Path) -> None:
    """Activity arriving during installation prevents a normal restart. It is told apart from a restart that failed."""
    unit(account, "paper", signal=f"limn-v1 1.0.0 101 {NOW} 0 1")
    with pytest.raises(FleetDeferred, match="^paper: busy$"):
        restart_fleet(["paper"], "1.1.0", binary=account / "limn")
    assert not (account / "restarts").exists()


def test_activity_before_a_later_restart_is_told_as_activity(account: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second instance is opened while the first restarts. What the caller hears is that, with the time to wait, and
    not that a restart failed: a good release was quarantined for it."""
    monkeypatch.setattr(update_fleet_service, "_ready", lambda *_args: True)
    unit(account, "a")
    unit(account, "a", after=True, pid=102, version="1.1.0")
    unit(account, "b", pid=201)
    certify = update_fleet_service._certify

    def opened(*args: object) -> None:
        """Somebody opens b once a is up."""
        certify(*args)
        unit(account, "b", pid=201, signal=f"limn-v1 1.0.0 201 {NOW} {NOW - 100} 0")

    monkeypatch.setattr(update_fleet_service, "_certify", opened)
    with pytest.raises(FleetDeferred, match="^b: used in the last 15 minutes$") as use:
        restart_fleet(["a", "b"], "1.1.0", binary=account / "limn")
    assert use.value.retry == 800
    assert (account / "restarts").read_text() == "try-restart a\n"


STOPPED = {"state": "inactive", "pid": 0, "signal": ""}
BROKEN = {"state": "failed", "pid": 0, "signal": ""}


def clock(monkeypatch: pytest.MonkeyPatch, tick: Callable[[], None] = lambda: None) -> None:
    """A time of its own for the fleet: a second passes only while it waits, and tick is what happens meanwhile."""
    seconds = [0.0]

    def sleep(some: float) -> None:
        """Nobody waits for real."""
        seconds[0] += some
        tick()

    monkeypatch.setattr(update_fleet_service, "time", SimpleNamespace(monotonic=lambda: seconds[0], sleep=sleep))


@pytest.mark.parametrize(
    ("now", "later", "done"),
    [
        ({"signal": f"limn-v1 1.0.0 101 {NOW} {NOW} 1"}, None, ""),
        ({"signal": f"limn-v1 1.0.0 101 {NOW - 600} {NOW - 700} 0"}, None, ""),
        ({"version": "1.1.0"}, None, "try-restart"),
        ({"signal": f"limn-v1 1.0.0 99 {NOW} {NOW} 1"}, None, "try-restart"),
        ({"signal": ""}, None, "try-restart"),
        (BROKEN, None, "restart"),
        ({**BROKEN, "state": "auto-restart"}, None, "restart"),
        (STOPPED, None, ""),
        ({**STOPPED, "job": "77"}, {"pid": 300}, ""),
        ({**STOPPED, "job": "77"}, {"pid": 200, "version": "1.1.0"}, "try-restart"),
        ({"state": "deactivating", "version": "1.1.0", "job": "77"}, STOPPED, ""),
        ({"state": "deactivating", "version": "1.1.0"}, {**BROKEN, "state": "auto-restart"}, "restart"),
    ],
    ids=[
        "in use",
        "silent for ten minutes",
        "new release",
        "signal of another process",
        "no signal",
        "failed",
        "about to be started again",
        "stopped",
        "starting on the old release",
        "starting on the new release",
        "being stopped",
        "breaking down",
    ],
)
def test_a_postponed_update_restarts_only_what_is_not_known_to_run_the_old_release(
    account: Path,
    monkeypatch: pytest.MonkeyPatch,
    now: dict[str, object],
    later: dict[str, object] | None,
    done: str,
) -> None:
    """The process itself must have named the old release; how long ago does not matter. Everything else on record is
    brought back to it, but for a unit that a person stopped. What systemd is at is let to its end first. A process is
    replaced only while it is there, so that a stop that comes at the last moment holds."""
    monkeypatch.setattr(update_fleet_service, "_ready", lambda *_args: True)
    clock(monkeypatch, lambda: unit(account, "paper", **(later or now)))
    unit(account, "paper", **now)
    unit(account, "paper", after=True, pid=400)
    begun: list[str] = []
    return_fleet(["paper"], "1.0.0", binary=account / "limn", begun=(), begin=begun.append)
    restarts = account / "restarts"
    assert (restarts.read_text() if restarts.exists() else "") == (f"{done} paper\n" if done else "")
    assert begun == (["paper"] if done else [])


@pytest.mark.parametrize("ends", [STOPPED, BROKEN], ids=["stopped", "broke down"])
def test_a_server_that_a_person_stops_while_it_is_brought_back_stays_stopped(
    account: Path, monkeypatch: pytest.MonkeyPatch, ends: dict[str, object]
) -> None:
    """It is not running when its answer is awaited. That is a failure only when nobody stopped it."""
    clock(monkeypatch)
    unit(account, "paper", version="1.1.0")
    unit(account, "paper", after=True, **ends)
    wanted = nullcontext() if ends is STOPPED else pytest.raises(RuntimeError, match="^recovery failed for paper ")
    with wanted:
        return_fleet(["paper"], "1.0.0", binary=account / "limn", begun=(), begin=lambda _name: None)
    assert (account / "restarts").read_text() == "try-restart paper\n"


@pytest.mark.parametrize("then", [{"pid": 300}, BROKEN, None], ids=["comes up", "breaks down again", "is refused"])
def test_a_broken_instance_that_is_not_the_updates_own_gets_one_start(
    account: Path, then: dict[str, object] | None
) -> None:
    """Somebody started it while uv replaced the package, and there was nothing to run. Whether it runs now is not what
    the return depends on."""
    unit(account, "paper")
    unit(account, "other", **BROKEN)
    if then:
        unit(account, "other", after=True, **then)
    begun: list[str] = []
    return_fleet(["paper"], "1.0.0", binary=account / "limn", begun=(), begin=begun.append)
    assert (account / "restarts").read_text() == "restart other\n"
    assert not begun


@pytest.mark.parametrize(
    ("name", "now", "told"),
    [
        ("other", {"signal": ""}, FleetDeferred),
        ("other", {"pid": 300, "signal": f"limn-v1 1.1.0 300 {NOW} {NOW} 0"}, FleetDeferred),
        ("other", BROKEN, FleetDeferred),
        ("other", STOPPED, None),
        ("paper", {"pid": 300, "signal": ""}, FleetDeferred),
        ("paper", {"signal": "nonsense"}, RuntimeError),
        ("paper", BROKEN, RuntimeError),
        ("paper", STOPPED, RuntimeError),
    ],
    ids=[
        "another that has not said a word",
        "another that is up",
        "another that did not come up",
        "another that is stopped",
        "a new process that has not said a word",
        "unreadable",
        "broken",
        "stopped",
    ],
)
def test_a_start_during_the_installation_is_use(
    account: Path, name: str, now: dict[str, object], told: type[RuntimeError] | None
) -> None:
    """A process takes a while to say its first word, and every one that the update had looked at had said it. What is
    wrong with one of those is a failure as ever."""
    unit(account, "paper")
    unit(account, name, **now)
    if told is None:
        assert still_idle(["paper"]) == {"paper": 101}
        return
    with pytest.raises(RuntimeError) as error:
        still_idle(["paper"])
    assert type(error.value) is told
    if isinstance(error.value, FleetDeferred):
        assert str(error.value) == f"{name}: started just now" and error.value.retry == 900


@pytest.mark.parametrize("answers", [True, False])
def test_a_server_that_an_earlier_run_brought_back_has_to_answer(
    account: Path, monkeypatch: pytest.MonkeyPatch, answers: bool
) -> None:
    """It names the old release, as one that nobody touched. But that run was cut off before it saw an answer, or after it
    had seen a refusal. It is asked, and not restarted again: somebody may be using it by now."""
    monkeypatch.setenv("LIMN_WAIT", "1")
    monkeypatch.setattr(update_fleet_service, "_ready", lambda *_args: answers)
    unit(account, "paper", signal=f"limn-v1 1.0.0 101 {NOW} {NOW} 1")
    wanted = nullcontext() if answers else pytest.raises(RuntimeError, match="^recovery failed for paper ")
    with wanted:
        return_fleet(["paper"], "1.0.0", binary=account / "limn", begun=("paper",), begin=lambda _name: None)
    assert not (account / "restarts").exists()


@pytest.mark.parametrize(
    ("state", "job", "told"),
    [
        ("failed", "", "the release"),
        ("auto-restart", "", "the release"),
        ("inactive", "", "the visitor"),
        ("inactive", "77", "the visitor"),
        ("active", "", "the visitor"),
    ],
)
def test_a_server_that_broke_down_after_its_restart_is_the_releases_fault(
    account: Path, monkeypatch: pytest.MonkeyPatch, state: str, job: str, told: str
) -> None:
    """It was certified on the new release, and then another one turns out to be in use. Only what systemd calls a failure
    counts: a person may have stopped the first one, or be restarting it."""
    monkeypatch.setattr(update_fleet_service, "_ready", lambda *_args: True)
    unit(account, "a")
    unit(account, "a", after=True, pid=102, version="1.1.0")
    unit(account, "b", pid=201)
    certify = update_fleet_service._certify

    def opened(*args: object) -> None:
        """a is up. Then it ends, and somebody opens b."""
        certify(*args)
        unit(account, "a", state=state, pid=102 if state == "active" else 0, version="1.1.0", job=job)
        unit(account, "b", pid=201, signal=f"limn-v1 1.0.0 201 {NOW} {NOW} 1")

    monkeypatch.setattr(update_fleet_service, "_certify", opened)
    with pytest.raises(
        RuntimeError, match="^a: ended with a failure" if told == "the release" else "^b: busy$"
    ) as error:
        restart_fleet(["a", "b"], "1.1.0", binary=account / "limn")
    assert isinstance(error.value, FleetDeferred) == (told == "the visitor")


def test_recovery_retries_all_targets_after_failure(account: Path) -> None:
    """Previously active units including failed ones are restored even if another restart fails."""
    unit(account, "a", state="failed", pid=0, signal="")
    unit(account, "b", state="inactive", pid=0, signal="")
    unit(account, "other", state="inactive", pid=0, signal="")
    with pytest.raises(RuntimeError, match="a"):
        restart_fleet(["a", "b"], "1.0.0", binary=account / "limn", recovery=True)
    assert (account / "restarts").read_text().splitlines() == ["restart a", "restart b"]


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("version", "wrong version"),
        ("unchanged-pid", "did not replace"),
        ("stopped", "active Limn instances changed"),
        ("changed-fleet", "other: started just now"),
    ],
)
def test_cannot_certify_a_skipped_or_wrong_restart(account: Path, problem: str, message: str) -> None:
    """Unit identity, version and membership must agree with the requested transition."""
    unit(account, "paper")
    if problem == "stopped":
        unit(account, "paper", state="inactive", pid=0, signal="")
    if problem == "changed-fleet":
        unit(account, "other")
    unit(
        account,
        "paper",
        after=True,
        pid=101 if problem == "unchanged-pid" else 102,
        version="1.0.0" if problem == "version" else "1.1.0",
    )
    with pytest.raises(RuntimeError, match=message):
        restart_fleet(["paper"], "1.1.0", binary=account / "limn")
    if problem in ("stopped", "changed-fleet"):
        assert not (account / "restarts").exists()


def test_refresh_preserves_handwritten_unit(account: Path) -> None:
    """The installed shell manager may render generated templates only."""
    template = account / "limn@.service"
    template.write_text("# manually managed\n")
    result = subprocess.run(["limn", "_auto-refresh-unit"], timeout=5, check=False)
    assert result.returncode != 0
    assert template.read_text() == "# manually managed\n"
    template.unlink()
    subprocess.run(["limn", "_auto-refresh-unit"], timeout=5, check=True)
    assert template.read_text().startswith("# limn:generated")
    assert "Environment=LIMN_READINESS_INSTANCE=%i" in template.read_text().splitlines()


@pytest.mark.parametrize("name", ["serve", "paper.service", "a/b", "*", "one\ntwo", "--all"])
def test_recovery_targets_only_configured_instance_names(account: Path, name: str) -> None:
    """Corrupt journal identifiers never reach systemctl as patterns, paths or options."""
    with pytest.raises(RuntimeError, match="instance name"):
        restart_fleet([name], "1.0.0", binary=account / "limn", recovery=True)
    assert not (account / "restarts").exists()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux systemd readiness checks use /proc")
@pytest.mark.parametrize(
    ("response", "same_process", "body"),
    [
        (200, True, b'{"name":"limn","version":"1.1.0"}'),
        (401, True, b""),
        (302, True, b'{"name":"limn","version":"1.1.0"}'),
        (500, True, b'{"name":"limn","version":"1.1.0"}'),
        (200, False, b""),
        (200, True, b'{"name":"limn","version":"1.0.0"}'),
        (200, True, b'{"name":"other","version":"1.1.0"}'),
        (200, True, b'{"name":"limn","version":"1.1.0","version":"1.1.0"}'),
        (200, True, b"malformed"),
        (200, True, b'{"name":"limn","version":"1.1.0"}' + b" " * 512),
    ],
)
def test_restart_certifies_loopback_http(
    account: Path, monkeypatch: pytest.MonkeyPatch, response: int, same_process: bool, body: bytes
) -> None:
    """Only the replacement's version endpoint may receive a proof, even when another address shares its port. The time
    to certify is over once a proof has come: a check that gave up before this process took its connection is made
    again, as it is after a real restart."""
    requests: list[tuple[str, bool, str | None]] = []
    if same_process:
        monkeypatch.setenv("LIMN_WAIT", "60")
        clock = SimpleNamespace(monotonic=lambda: time.monotonic() + 60 * len(requests), sleep=time.sleep)
        monkeypatch.setattr(update_fleet_service, "time", clock)

    class Probe(BaseHTTPRequestHandler):
        """Record the local HTTP effect without logging credentials."""

        def do_GET(self) -> None:
            """Verify the one-use proof in the process that accepted the connection."""
            requests.append(
                (
                    self.path,
                    readiness.verify(self.headers.get("X-Limn-Readiness", "")),
                    self.headers.get("Authorization"),
                )
            )
            self.send_response_only(response)
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Probe) as server, HTTPServer(("127.0.0.2", server.server_port), Probe):
        readiness = start_readiness("paper", server.server_port)
        unit(account, "paper", pid=1 if os.getpid() != 1 else 2)
        pid = os.getpid() if same_process else 4294967295
        unit(account, "paper", after=True, pid=pid, signal=f"limn-v1 1.1.0 {pid} {NOW} {NOW} 0")
        (account / "paper.env").write_text(f"PORT={server.server_port}\n")
        token = account / "paper.token"
        token.write_text("limn_test\n")
        token.chmod(0o600)
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            if response == 200 and same_process and body == b'{"name":"limn","version":"1.1.0"}':
                restart_fleet(["paper"], "1.1.0", binary=account / "limn")
            else:
                with pytest.raises(RuntimeError) as failure:
                    restart_fleet(["paper"], "1.1.0", binary=account / "limn")
                assert "limn_test" not in str(failure.value)
                if response == 401:
                    assert "HTTP 401" in str(failure.value)
        finally:
            server.shutdown()
            thread.join(3)
            readiness.close()
    assert requests == ([("/api/version", True, None)] if same_process else [])
    assert (account / "restarts").read_text() == "try-restart paper\n"


def test_a_server_that_would_not_start_again_is_not_restarted(account: Path) -> None:
    """A server goes on without its manuscript folder and does not start without it. An update restarted it, went back and
    could not start it on the old version either, so the recovery failed for good."""
    unit(account, "paper", pid=os.getpid())
    (account / "paper.env").write_text(f"PORT=18999\nMANUSCRIPT={account}/moved-away\n")
    with pytest.raises(RuntimeError, match="paper: its manuscript folder is gone"):
        update_fleet_service.preflight_fleet({"paper": os.getpid()}, "1.0.0", binary=account / "limn")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux systemd readiness checks use /proc")
def test_unaccepted_connection_never_reads_or_sends_proof() -> None:
    """Owning a listening socket is insufficient until the server has accepted this connection."""

    def forbidden(*_args: object) -> str:
        pytest.fail("read the readiness key before confirming the accepted socket")

    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        assert update_fleet_service.probe_main("paper", os.getpid(), server.server_port, "1.0.0", forbidden) == 1
        server.socket.settimeout(1)
        with server.socket.accept()[0] as peer:
            peer.settimeout(1)
            assert peer.recv(1) == b""


def test_manual_idle_exception_is_bound_to_one_unit_pid_and_prior_activity(account: Path) -> None:
    fleet = update_fleet_service
    unit(account, "paper", signal=f"limn-v1 1.0.0 101 {NOW} {NOW - 10} 0")
    permit = fleet.ManualWindow("paper", 101, NOW - 8)
    assert fleet.idle_fleet("1.0.0", permit) == {"paper": 101}
    for target in [
        None,
        fleet.ManualWindow("other", 101, NOW - 8),
        fleet.ManualWindow("paper", 102, NOW - 8),
        fleet.ManualWindow("paper", 101, NOW - 11),
    ]:
        with pytest.raises(fleet.FleetDeferred):
            fleet.idle_fleet("1.0.0", target)
    unit(account, "paper", signal=f"limn-v1 1.0.0 101 {NOW} {NOW - 10} 1")
    with pytest.raises(fleet.FleetDeferred):
        fleet.idle_fleet("1.0.0", permit)
