"""The accepting process reports only ephemeral activity, even with no viewer traffic."""

import os
import socket
import sys
import tempfile
import threading
import time
from contextlib import ExitStack

import pytest
from hypothesis import given, strategies as st

from limn import server as composition
from limn.builds import latex_build
from limn.revisions.jobs import RunningComparison
from limn.runtime.activity import RequestActivity, StatusReporter
from limn.runtime.startup import StartupRefused, app_version
from limn.web.tests.connection_support import running_listener

from helpers import TEX


@pytest.fixture
def receiver(monkeypatch):
    """Give systemd's notification address to a real, test-owned datagram socket with a short Unix path."""
    with tempfile.TemporaryDirectory(dir="/tmp") as folder, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        path = folder + "/notify"
        sock.bind(path)
        sock.settimeout(2)
        monkeypatch.setenv("NOTIFY_SOCKET", path)
        yield sock


@pytest.fixture
def server_args(tmp_path, monkeypatch):
    """Let the kernel bind port zero and keep all startup writes inside a fresh instance."""
    monkeypatch.setattr(composition.startup, "free_port", lambda: 0)
    manuscript = tmp_path / "paper"
    manuscript.mkdir()
    (manuscript / "private.md").write_text("A private document", encoding="utf-8")
    return ["--manuscript", str(manuscript), "--doc", "body=Private:private.md", "--state-dir", str(tmp_path / "state")]


@pytest.mark.parametrize("options", [[], ["--max-connections", "2"]])
def test_idle_listener_reports_only_process_version_and_activity(server_args, receiver, options):
    """Both real listener loops send status without a request, a request log, or manuscript metadata."""
    args = composition.build_arg_parser().parse_args([*server_args, *options])
    before = int(time.monotonic())
    started = composition.start(args)
    assert not isinstance(started, StartupRefused)
    try:
        with running_listener(started.server) as run:
            packet = receiver.recv(4096)
            prefix, version, pid, now, last_use, busy = packet.decode("ascii").split(" ")
            assert (prefix, version, pid, busy) == ("STATUS=limn-v1", app_version(), str(os.getpid()), "0")
            assert before <= int(last_use) <= int(now) <= int(time.monotonic())
        assert not run.errors
    finally:
        started.runtime.stop()


@pytest.mark.parametrize("comparison", [False, True])
def test_builds_without_a_live_http_request_report_busy(server_args, tmp_path, receiver, monkeypatch, comparison):
    """A second document being compiled or a registered comparison alone keeps the process busy."""
    compiling, release = threading.Event(), threading.Event()

    def hold_compiler(*_args, **_kwargs):
        """Hold the real background worker at the external compiler until the listener's first report."""
        compiling.set()
        assert release.wait(timeout=10)
        return 1, "test compiler stopped", False

    if not comparison:
        (tmp_path / "paper" / "main.tex").write_text(TEX, encoding="utf-8")
        server_args.extend(["--doc", "paper=Article:main.tex"])
        monkeypatch.setattr(latex_build, "run_logged", hold_compiler)
    started = composition.start(composition.build_arg_parser().parse_args(server_args))
    assert not isinstance(started, StartupRefused)
    try:
        with started.server:
            if comparison:
                jobs = started.runtime.revision_jobs
                with jobs.lock:
                    jobs.active["private"] = RunningComparison({})
            else:
                assert compiling.wait(timeout=3)
            started.server.service_actions()
            assert receiver.recv(4096).endswith(b" 1")
    finally:
        release.set()
        started.runtime.stop()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux abstract Unix domain sockets")
def test_full_abstract_socket_cannot_stall_the_listener():
    """Systemd's @ address reaches a Linux socket. Even a full receiver queue cannot block the next poll."""
    now = 50
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.bind("")
        address = sock.getsockname()
        report = StatusReporter("@" + address[1:].decode(), RequestActivity(lambda: now), lambda: False)
        sock.setblocking(False)
        report()
        assert sock.recv(256).endswith(b" 50 50 0")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.setblocking(False)
            with pytest.raises(BlockingIOError):
                for _ in range(65536):
                    sender.sendto(b"full", address)
            now += 5
            thread = threading.Thread(target=report, daemon=True)
            thread.start()
            try:
                thread.join(timeout=2)
                assert not thread.is_alive()
            finally:
                sock.recv(256)
                thread.join(timeout=2)


def test_heartbeat_tracks_background_work_and_recovers_from_notification_failure(receiver):
    """A missing socket loses only that update. A build or in-flight request is busy even during a long quiet spell."""
    now = 100
    activity = RequestActivity(clock=lambda: now)
    building = False
    address = receiver.getsockname()
    os.unlink(address)
    report = StatusReporter(address, activity, lambda: building)
    report()
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as replacement:
        replacement.bind(address)
        replacement.setblocking(False)
        prefix = f"STATUS=limn-v1 {app_version()} {os.getpid()}"
        now = 105
        report()
        assert replacement.recv(256) == f"{prefix} 105 100 0".encode()
        now = 109
        report()
        with pytest.raises(BlockingIOError):
            replacement.recv(256)
        now = 110
        report()
        assert replacement.recv(256) == f"{prefix} 110 100 0".encode()
        building = True
        now = 111
        report()
        assert replacement.recv(256) == f"{prefix} 111 100 1".encode()
        building = False
        now = 115
        with activity.request():
            now = 2000
            report()
            assert replacement.recv(256) == f"{prefix} 2000 115 1".encode()
        now = 2005
        report()
        assert replacement.recv(256) == f"{prefix} 2005 2000 0".encode()


@given(st.lists(st.tuples(st.booleans(), st.booleans()), min_size=1, max_size=80))
def test_overlapping_requests_stay_busy_until_the_last_one_finishes(events):
    """Arbitrary overlaps and unwinding retain the last use time and never leave a phantom request."""
    now = 0
    activity = RequestActivity(clock=lambda: now)
    requests = []
    last_use = now
    with ExitStack() as pending:
        for now, (start, renew) in enumerate(events, 1):
            if start or not requests:
                request = pending.enter_context(ExitStack())
                request.enter_context(activity.request(renew=renew))
                requests.append((request, renew))
            else:
                request, renew = requests.pop(0)
                request.close()
            if renew:
                last_use = now
            assert activity.snapshot() == (now, last_use, bool(requests))
        if any(renew for _, renew in requests):
            last_use = now
    assert activity.snapshot() == (now, last_use, False)


def test_manual_update_only_discounts_the_requesting_human():
    clock = [100]
    activity = RequestActivity(lambda: clock[0])
    assert activity.manual_wait("reader") == 900
    clock[0] += 901
    with activity.request(login="reader"):
        assert activity.manual_wait("reader") == 0
    assert activity.manual_wait("someone") == 900
    clock[0] += 50
    with activity.request():
        pass
    clock[0] += 30
    with activity.request(login="reader"):
        pass
    assert activity.manual_wait("reader") == 870
    with activity.request(renew=False):
        assert activity.manual_wait("reader") == 870
    clock[0] += 871
    assert activity.manual_wait("reader") == 0
