"""Issue a short-lived proposal and hand the accepted job off to a separate user unit."""

import json
import os
import secrets
import subprocess
import time
from collections.abc import Sequence
from dataclasses import asdict, replace
from pathlib import Path

from limn.security import people_store

from .update_artifacts_service import release_commit
from .update_fleet_service import FleetDeferred, ManualWindow, running_fleet
from .update_journal_parse import read_pending, version_key
from .update_journal_store import MAX_RECORD_BYTES, account_lock, owned, read, user_units, write
from .update_schedule_service import MARKER, TIMER, viewer_unit, write_runner
from .update_systemd_service import reload_units, systemctl
from .update_transaction_service import Approval, RecoveryUnfinished, Tools, run_update
from .update_viewer_parse import Grant, Proposal, parse_grants, parse_proposal, parse_result

UNIT = "limn-viewer-update.service"
ERRORS = (OSError, RuntimeError, ValueError, subprocess.SubprocessError)
LIFETIME = 180


def configure(state: Path, tools: Tools | None, args: Sequence[str]) -> None:
    """Only the CLI can replace the account grant or install the fixed service command."""
    if not args:
        write(state / "viewer-grant", "")
        print("Viewer installation permission revoked.")
        return
    if len(args) < 3 or not tools:
        raise ValueError("expected INSTANCE PROVIDER LOGIN [LOGIN ...]")
    name, provider, *logins = args
    if len(set(logins)) != len(logins):
        raise ValueError("duplicate viewer update login")
    # Independent generations keep the latest account result private to its requester.
    grants = [Grant(name, provider, login, secrets.token_hex(16)) for login in logins]
    if len(grants) == 1:
        record = json.dumps(asdict(grants[0]))
    else:
        owners = {grant.login: grant.generation for grant in grants}
        record = json.dumps(dict(name=name, provider=provider, owners=owners))
    if len(record) > MAX_RECORD_BYTES:
        raise ValueError("viewer update roster too large")
    parse_grants(record)
    if systemctl("is-enabled", TIMER, once=True).strip() != "enabled":
        raise RuntimeError("enable automatic updates first")
    path = user_units() / UNIT
    if owned(path) and not read(path).startswith(MARKER):
        raise RuntimeError("refusing to replace an unmanaged service")
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, viewer_unit(tools, state))
    reload_units()
    write(state / "viewer-grant", record)
    print("Viewer update permissions replaced on", name, "for", len(grants), "owner(s)")


def grant_for(state: Path, provider: str, login: str) -> Grant | None:
    """No opt-in, no authority. Regranting the same login invalidates all prior proposals."""
    raw = read(state / "viewer-grant")
    if not raw:
        return None
    grant = parse_grants(raw).get(login)
    return grant if grant and grant.provider == provider else None


def _available(state: Path, grant: Grant, candidate: str, *, once: bool = False) -> None:
    """RuntimeError unless the grant still holds, the timer is on and candidate may be installed. once is for a request
    the settings dialog waits for: a connection that systemd drops is told at once and not asked for again."""
    if (
        grant_for(state, grant.provider, grant.login) != grant
        or systemctl("is-enabled", TIMER, once=once).strip() != "enabled"
        or not read(user_units() / UNIT).startswith(MARKER)
        or owned(state / "pending.json")
        or read(state / "blocked") == candidate
    ):
        raise RuntimeError("update unavailable")


def propose(state: Path, grant: Grant, current: str, candidate: str, people: Path) -> Proposal:
    """Require this server to be the generated unit's current MainPID. The dialog waits for it, so systemd is asked once."""
    if version_key(candidate) <= version_key(current):
        raise ValueError("not a newer release")
    _available(state, grant, candidate, once=True)
    fleet = running_fleet(once=True)
    if fleet.get(grant.name) != os.getpid():
        raise RuntimeError("not designated instance")
    commit = release_commit(candidate, state)
    return Proposal(
        grant,
        current,
        candidate,
        commit,
        fleet,
        str(people.absolute()),
        int(time.time()) + LIFETIME,
        secrets.token_hex(16),
    )


def _record(state: Path, job: Proposal, status: str, retry: int = 0) -> None:
    write(
        state / "viewer-result",
        json.dumps(
            {
                "status": status,
                "ticket": job.ticket,
                "version": job.candidate,
                "people": job.people,
                "generation": job.grant.generation,
                "at": int(time.time()),
                "retry": retry,
            }
        ),
    )


def _result(state: Path, grant: Grant, people: Path) -> dict[str, object]:
    """The recorded result of this owner's latest job, or an empty one."""
    raw = read(state / "viewer-result")
    return parse_result(raw, grant, str(people.absolute()), int(time.time())) if raw else {}


def _running() -> bool:
    """Whether the one-shot unit still works on a job. True when systemd does not say, and it is asked once: the dialog
    waits for the answer and comes back for the next."""
    try:
        state = systemctl("show", "-p", "ActiveState", "--value", UNIT, once=True).strip()
    except ERRORS:
        return True
    return state not in ("inactive", "failed")


def _cut_off(state: Path, version: str) -> str:
    """The status of an installation whose unit ended without recording one (killed, power off), from what it left."""
    if pending := read(state / "pending.json"):  # the recovery is due, or has failed for good
        return "failed" if read_pending(pending).phase == "failed" else "preparing"
    if read(state / "blocked") == version:
        return "rolled_back"
    last = read(state / "last")
    return "updated" if last.startswith("updated ") and last.endswith(f" to {version}") else "failed"


def outcome(state: Path, grant: Grant, people: Path) -> dict[str, object]:
    """Expose only a fixed vocabulary, never the account journal or another instance's result."""
    result = _result(state, grant, people)
    if result.get("status") != "preparing" or _running():
        return result
    result = _result(state, grant, people)  # the unit may have recorded its end after the first look
    if result.get("status") == "preparing":
        result["status"] = _cut_off(state, str(result["version"]))
    return result


def submit(state: Path, proposal: Proposal, cutoff: int) -> None:
    """Publish a single job under the same lock as CLI, recovery and scheduled installs. The dialog waits for it, so
    systemd is asked once; a job whose unit did not start is taken back and recorded as failed."""
    job = replace(proposal, cutoff=cutoff)
    with account_lock(state):
        _available(state, job.grant, job.candidate, once=True)
        fleet = running_fleet(once=True)
        if time.time() >= job.expires or fleet != job.fleet or fleet.get(job.grant.name) != os.getpid():
            raise RuntimeError("expired or changed target")
        existing = read(state / "viewer-job")
        if existing and parse_proposal(existing).expires > time.time():
            raise FleetDeferred("another update is queued")
        write(state / "viewer-job", json.dumps(asdict(job)))
        _record(state, job, "queued")
        try:
            systemctl("start", "--no-block", UNIT, once=True)
        except ERRORS:
            write(state / "viewer-job", "")
            _record(state, job, "failed")
            raise


def execute(state: Path, tools: Tools, current: str) -> None:
    """Called only under the account lock by the one-shot unit. Never retry a consumed request."""
    raw = read(state / "viewer-job")
    if not raw:
        return
    write(state / "viewer-job", "")
    job = parse_proposal(raw)
    grant = job.grant

    def validate() -> None:
        """Ask again what the approval rests on. Nobody waits for it: a dropped connection is outwaited, for the approval
        is used up already."""
        _available(state, grant, job.candidate)
        if grant.provider != "local" and not people_store.current_owner(Path(job.people), grant.login):
            raise RuntimeError("owner permission revoked")
        if current != job.current or job.fleet != running_fleet() or job.commit != release_commit(job.candidate, state):
            raise RuntimeError("approval changed")

    try:
        if time.time() >= job.expires or job.cutoff > int(time.monotonic()):
            raise RuntimeError("expired request")
        _record(state, job, "preparing")
        validate()
        write_runner(state)
        window = ManualWindow(grant.name, job.fleet[grant.name], job.cutoff)
        run_update(state, tools, current, Approval(job.candidate, job.commit, job.fleet, window, validate))
    except FleetDeferred as error:
        _record(state, job, "busy", error.retry)
    except RecoveryUnfinished:
        raise  # It stays "preparing": the run that puts the previous release back decides how it ended.
    except ERRORS:
        _record(
            state,
            job,
            "rolled_back"
            if not owned(state / "pending.json") and read(state / "blocked") == job.candidate
            else "failed",
        )
        raise
    else:
        _record(state, job, "updated")
