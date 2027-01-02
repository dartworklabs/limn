"""Account-scoped viewer approval handles and one-shot installation."""

import json
import os
from dataclasses import asdict
from pathlib import Path

import pytest

from limn.administration import update_viewer_service as service
from limn.administration.update_journal_parse import Pending
from limn.administration.update_journal_store import private_dir, read, state_dir, write
from limn.administration.update_transaction_service import Tools
from limn.administration.update_viewer_parse import Grant, parse_result


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setenv("LIMN_READINESS_INSTANCE", "paper")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LIMN_USER_UNIT_DIR", str(tmp_path / "units"))
    monkeypatch.setattr(service, "systemctl", lambda *args, **_options: "enabled")
    monkeypatch.setattr(service, "reload_units", lambda: None)
    monkeypatch.setattr(service, "running_fleet", lambda **_options: {"paper": os.getpid()})
    monkeypatch.setattr(service, "release_commit", lambda *args: "a" * 40)
    state = state_dir()
    private_dir(state)
    tools = Tools(tmp_path / "uv", tmp_path / "limn", tmp_path / "python")
    service.configure(state, tools, ["paper", "local", "alice"])
    return state, tools


def test_one_approval_binds_the_fleet_release_and_issuer(account, monkeypatch):
    state, tools = account
    grant = service.grant_for(state, "local", "alice")
    assert grant
    assert not service.grant_for(state, "local", "bob")
    assert not service.grant_for(state, "tailscale", "alice")
    request = service.propose(state, grant, "1.0.0", "1.1.0", Path("/unused"))
    calls = []
    asked = []

    def running_fleet(once=False):
        """The fleet, and whether the query is given up at the first lost connection."""
        asked.append(once)
        return {"paper": os.getpid()}

    monkeypatch.setattr(service, "running_fleet", running_fleet)
    monkeypatch.setattr(service, "write_runner", lambda state: None)

    def run_update(state, tools, version, approval):
        approval.validate()
        calls.append((approval.version, approval.commit, approval.fleet))

    monkeypatch.setattr(service, "run_update", run_update)
    service.submit(state, request, 0)
    assert asked == [True]  # the dialog waits for this answer
    service.execute(state, tools, "1.0.0")
    assert asked == [True, False, False]  # nobody waits for the installation, which asks again
    assert calls == [("1.1.0", "a" * 40, {"paper": os.getpid()})]
    assert service.outcome(state, grant, Path("/unused"))["status"] == "updated"
    service.execute(state, tools, "1.0.0")
    assert len(calls) == 1


@pytest.mark.parametrize("problem", ["revoked", "release", "process", "expired", "quarantined", "pending"])
def test_never_install_a_changed_approval(account, monkeypatch, problem):
    state, tools = account
    grant = service.grant_for(state, "local", "alice")
    request = service.propose(state, grant, "1.0.0", "1.1.0", Path("/unused"))
    service.submit(state, request, 0)
    monkeypatch.setattr(service, "run_update", lambda *args: pytest.fail("installed"))
    if problem == "revoked":
        service.configure(state, tools, [])
    if problem == "release":
        monkeypatch.setattr(service, "release_commit", lambda *args: "b" * 40)
    if problem == "process":
        monkeypatch.setattr(service, "running_fleet", lambda **_options: {"paper": 1})
    if problem == "expired":
        monkeypatch.setattr(service.time, "time", lambda: request.expires + 1)
    if problem == "quarantined":
        write(state / "blocked", "1.1.0")
    if problem == "pending":
        write(state / "pending.json", "{}")
    with pytest.raises(RuntimeError):
        service.execute(state, tools, "1.0.0")
    assert "updated" not in read(state / "viewer-result")


@pytest.mark.parametrize(
    ("unit", "left", "status"),
    [
        ("activating", {}, "preparing"),
        ("", {}, "preparing"),
        ("failed", {}, "failed"),
        ("inactive", {"blocked": "1.1.0"}, "rolled_back"),
        ("failed", {"last": "updated 1.0.0 to 1.1.0"}, "updated"),
        ("failed", {"last": "deferred 1.1.0: a server was in use; back on 1.0.0"}, "busy"),
        ("failed", {"last": "deferred 1.0.9: a server was in use; back on 1.0.0"}, "failed"),
        ("failed", {"last": "deferred: paper: busy"}, "failed"),
        ("failed", {"pending.json": "installing"}, "preparing"),
        ("failed", {"pending.json": "deferring"}, "preparing"),
        ("failed", {"pending.json": "failed"}, "failed"),
    ],
)
def test_an_installation_that_was_killed_does_not_stay_in_preparation(account, monkeypatch, unit, left, status):
    """Settings said "preparing" for good when the unit ended without a result, also after the recovery."""
    state, tools = account
    grant = service.grant_for(state, "local", "alice")
    service.submit(state, service.propose(state, grant, "1.0.0", "1.1.0", Path("/unused")), 0)
    monkeypatch.setattr(service, "write_runner", lambda state: None)

    def killed(*args):
        """The process ends here, with nothing more written."""
        raise KeyboardInterrupt

    monkeypatch.setattr(service, "run_update", killed)
    with pytest.raises(KeyboardInterrupt):
        service.execute(state, tools, "1.0.0")

    def systemctl(*args, **_options):
        """The state of the unit; no answer at all for an empty one."""
        if not unit:
            raise RuntimeError("systemctl --user show failed")
        return unit

    monkeypatch.setattr(service, "systemctl", systemctl)
    for name, text in left.items():
        if name == "pending.json":
            text = json.dumps(asdict(Pending("1.0.0", "1.1.0", "a" * 64, ["paper"], False, text)))
        write(state / name, text)
    assert service.outcome(state, grant, Path("/unused"))["status"] == status


def test_viewer_checks_cache_public_version_but_scope_approvals(account, monkeypatch):
    from limn.administration import update_request_service as requests
    from limn.runtime.activity import RequestActivity

    now = [0]
    activity = RequestActivity(lambda: now[0])
    updates = requests.ViewerUpdates(activity)
    calls = []
    monkeypatch.setattr(requests, "latest_version", lambda: calls.append(1) or "1.1.0")
    params = ("1.0.0", Path("/unused"))
    now[0] = 920
    with activity.request(login="alice"):
        pass
    now[0] += 2
    info = updates.check("alice", "local", True, *params)
    assert info["count"] == 1
    assert updates.check("alice", "local", True, *params)["status"] == "limited"
    assert set(updates.check("bob", "local", True, *params)) == {"status", "current", "latest"}
    assert calls == [1]
    assert updates.apply("bob", "local", info["ticket"], *params)["status"] == "expired"
    assert updates.apply("alice", "local", info["ticket"], *params)["status"] == "queued"
    assert updates.apply("alice", "local", info["ticket"], *params)["status"] == "expired"
    assert requests.progress("bob", "local", params[1]) is None
    assert requests.progress("alice", "local", params[1])["ticket"] == info["ticket"]


def test_other_use_during_confirmation_stops_submission(account, monkeypatch):
    from limn.administration import update_request_service as requests
    from limn.runtime.activity import RequestActivity

    clock = [0]
    activity = RequestActivity(lambda: clock[0])
    updates = requests.ViewerUpdates(activity)
    monkeypatch.setattr(requests, "latest_version", lambda: "1.1.0")
    params = ("1.0.0", Path("/unused"))
    clock[0] = 1000
    info = updates.check("alice", "local", True, *params)
    with activity.request(login="bob"):
        pass
    clock[0] += 3
    assert updates.apply("alice", "local", info["ticket"], *params) == {"status": "busy", "retry": 897}
    assert not read(account[0] / "viewer-job")


@pytest.mark.parametrize("first,second", [("alice", "bob"), ("bob", "alice")])
def test_owners_have_independent_offers_and_one_queue(account, monkeypatch, first, second):
    from limn.administration import update_request_service as requests, update_schedule_service as schedule
    from limn.runtime.activity import RequestActivity

    state, tools = account
    monkeypatch.setattr(schedule, "_tools", lambda binary: tools)
    monkeypatch.setattr(schedule.sys, "platform", "linux")
    args = ["allow-viewer", "paper", "tailscale", "alice", "bob"]
    assert schedule.cmd_auto_update(args, tools.limn, "1.0.0") == 0
    clock = [0]
    updates = requests.ViewerUpdates(RequestActivity(lambda: clock[0]))
    clock[0] = 1000
    monkeypatch.setattr(requests, "latest_version", lambda: "1.1.0")
    params = ("1.0.0", state / "people.json")
    assert "ticket" not in updates.check("charlie", "tailscale", True, *params)
    assert service.grant_for(state, "trusted-proxy", first) is None
    a = updates.check(first, "tailscale", True, *params)["ticket"]
    b = updates.check(second, "tailscale", True, *params)["ticket"]
    assert a != b
    assert updates.apply(second, "tailscale", a, *params)["status"] == "expired"
    assert updates.apply(first, "tailscale", a, *params)["status"] == "queued"
    assert updates.apply(second, "tailscale", b, *params)["status"] == "busy"
    assert requests.progress(first, "tailscale", params[1])["ticket"] == a
    assert requests.progress(second, "tailscale", params[1]) == {"status": "idle"}
    assert requests.progress("charlie", "tailscale", params[1]) is None
    assert service.parse_proposal(read(state / "viewer-job")).grant.login == first


def test_replacing_owner_list_revokes_outstanding_approvals(account):
    state, tools = account
    service.configure(state, tools, ["paper", "tailscale", "alice", "bob"])
    requests = [
        service.propose(state, service.grant_for(state, "tailscale", login), "1.0.0", "1.1.0", Path("/unused"))
        for login in ("alice", "bob")
    ]
    service.configure(state, tools, ["paper", "tailscale", "bob"])
    assert not service.grant_for(state, "tailscale", "alice")
    assert service.grant_for(state, "tailscale", "bob")
    for request in requests:
        with pytest.raises(RuntimeError, match="unavailable"):
            service.submit(state, request, 0)
    assert not read(state / "viewer-job")
    service.configure(state, tools, [])
    assert not service.grant_for(state, "tailscale", "bob")


@pytest.mark.parametrize("logins", [[], ["alice", "alice"], ["alice", "agent:bot"], ["alice", ""]])
def test_invalid_owner_list_does_not_replace_the_existing_grant(account, logins):
    state, tools = account
    before = read(state / "viewer-grant")
    with pytest.raises(ValueError):
        service.configure(state, tools, ["paper", "tailscale", *logins])
    assert read(state / "viewer-grant") == before


def test_reject_shared_generation_across_owners(account):
    state, _ = account
    same = "a" * 32
    write(
        state / "viewer-grant",
        '{"name":"paper","provider":"tailscale","owners":{"alice":"%s","bob":"%s"}}' % (same, same),
    )
    with pytest.raises(ValueError):
        service.grant_for(state, "tailscale", "alice")


def test_simultaneous_owner_requests_dispatch_once(account, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from limn.administration import update_request_service as requests
    from limn.runtime.activity import RequestActivity

    state, tools = account
    logins = ("alice", "bob")
    service.configure(state, tools, ["paper", "tailscale", *logins])
    starts = []

    def control(*args, **_options):
        if args[0] == "start":
            starts.append(args)
        return "enabled"

    monkeypatch.setattr(service, "systemctl", control)
    monkeypatch.setattr(requests, "latest_version", lambda: "1.1.0")
    clock = [0]
    updates = requests.ViewerUpdates(RequestActivity(lambda: clock[0]))
    clock[0] = 1000
    params = ("1.0.0", state / "people.json")
    tickets = {login: updates.check(login, "tailscale", True, *params)["ticket"] for login in logins}
    ready = Barrier(2, timeout=5)

    def approve(login):
        ready.wait()
        return updates.apply(login, "tailscale", tickets[login], *params)["status"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(approve, logins)) == ["busy", "queued"]
    assert starts == [("start", "--no-block", service.UNIT)]


@pytest.mark.parametrize(("now", "told"), [(1000, 900), (1300, 600), (2000, 0), (1000 - 3600, 900)])
def test_the_wait_told_is_never_longer_than_the_one_recorded(now, told):
    """A deferred update says how many seconds are left of its wait. After the clock was set back an hour that is the
    whole wait again, not an hour more."""
    grant = Grant("paper", "tailscale", "alice@example.com", "f" * 32)
    raw = json.dumps(
        {"status": "busy", "ticket": "a" * 32, "version": "0.9.1", "people": "/p", "generation": "f" * 32}
        | {"at": 1000, "retry": 900}
    )
    assert parse_result(raw, grant, "/p", now)["retry"] == told
