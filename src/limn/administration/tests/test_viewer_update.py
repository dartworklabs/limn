"""Account-scoped viewer approval handles and one-shot installation."""

import os
from pathlib import Path

import pytest

from limn.administration import update_viewer_service as service
from limn.administration.update_journal_store import private_dir, read, state_dir, write
from limn.administration.update_transaction_service import Tools


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setenv("LIMN_READINESS_INSTANCE", "paper")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LIMN_USER_UNIT_DIR", str(tmp_path / "units"))
    monkeypatch.setattr(service, "systemctl", lambda *args: "enabled")
    monkeypatch.setattr(service, "reload_units", lambda: None)
    monkeypatch.setattr(service, "running_fleet", lambda: {"paper": os.getpid()})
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
    monkeypatch.setattr(service, "write_runner", lambda state: None)

    def run_update(state, tools, version, approval):
        approval.validate()
        calls.append((approval.version, approval.commit, approval.fleet))

    monkeypatch.setattr(service, "run_update", run_update)
    service.submit(state, request, 0)
    service.execute(state, tools, "1.0.0")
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
        monkeypatch.setattr(service, "running_fleet", lambda: {"paper": 1})
    if problem == "expired":
        monkeypatch.setattr(service.time, "time", lambda: request.expires + 1)
    if problem == "quarantined":
        write(state / "blocked", "1.1.0")
    if problem == "pending":
        write(state / "pending.json", "{}")
    with pytest.raises(RuntimeError):
        service.execute(state, tools, "1.0.0")
    assert "updated" not in read(state / "viewer-result")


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
