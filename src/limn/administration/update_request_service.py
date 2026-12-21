"""Per-server release cache, approval and read-only progress for the settings panel."""

import os
import threading
import time
from pathlib import Path
from typing import final

from limn.runtime.activity import RequestActivity

from .update_artifacts_service import latest_version
from .update_fleet_service import FleetDeferred
from .update_journal_parse import version_key
from .update_journal_store import UpdateInProgress, state_dir
from .update_viewer_parse import Proposal
from .update_viewer_service import ERRORS, grant_for, outcome, propose, submit


@final
class ViewerUpdates:
    """Bound to one listener. Never hold up status reads while contacting the release host."""

    def __init__(self, activity: RequestActivity) -> None:
        """Start with no cached release or outstanding approval."""
        self.activity = activity
        self.lock = threading.Lock()
        self.checked: dict[str, float] = {}
        self.expires = 0.0
        self.latest = ""
        self.offers: dict[str, Proposal] = {}

    def check(self, login: str, provider: str, owner: bool, current: str, people: Path) -> dict[str, object]:
        """Coalesce concurrent lookups and bound failed checks as well as successes."""
        if not self.lock.acquire(blocking=False):
            return {"status": "limited", "retry": 3}
        try:
            now = time.monotonic()
            self.checked = {k: v for k, v in self.checked.items() if v > now}
            if login in self.checked or len(self.checked) >= 128:
                return {"status": "limited", "retry": 5}
            self.checked[login] = now + 5
            if now >= self.expires:
                self.latest = ""
                self.expires = now + 45
                self.latest = latest_version()
            if not self.latest:
                return {"status": "unavailable"}
            result: dict[str, object] = {"current": current, "latest": self.latest, "status": "current"}
            if version_key(current) >= version_key(self.latest):
                return result
            result["status"] = "available"
            if owner:
                self._offer(result, login, provider, current, people)
            return result
        except ERRORS:
            return {"status": "unavailable"}
        finally:
            self.lock.release()

    def _offer(self, result: dict[str, object], login: str, provider: str, current: str, people: Path) -> None:
        try:
            state = state_dir()
            grant = grant_for(state, provider, login)
            if not grant or grant.name != os.environ.get("LIMN_READINESS_INSTANCE"):
                return
            wait = self.activity.manual_wait(login)
            if wait:
                result.update(status="busy", retry=wait)
                return
            job = propose(state, grant, current, self.latest, people)
            now = time.time()
            self.offers = {key: pending for key, pending in self.offers.items() if pending.expires > now}
            self.offers[login] = job
            result.update(ticket=job.ticket, count=len(job.fleet))
        except FleetDeferred:
            result["status"] = "busy"
        except ERRORS:
            result["status"] = "disabled"

    def apply(self, login: str, provider: str, ticket: str, current: str, people: Path) -> dict[str, object]:
        """Consume the approval once, including when dispatch fails or the server got busy."""
        if not self.lock.acquire(blocking=False):
            return {"status": "busy"}
        try:
            job = self.offers.get(login)
            if not job or job.ticket != ticket or job.grant.login != login or job.grant.provider != provider:
                return {"status": "expired"}
            del self.offers[login]
            if job.current != current or job.people != str(people.absolute()) or job.expires <= time.time():
                return {"status": "expired"}
            wait, cutoff = self.activity.manual_window(login)
            if wait:
                return {"status": "busy", "retry": wait}
            submit(state_dir(), job, cutoff)
            return {"status": "queued", "ticket": ticket, "version": job.candidate}
        except (FleetDeferred, UpdateInProgress):
            return {"status": "busy"}
        except ERRORS:
            return {"status": "failed"}
        finally:
            self.lock.release()


def progress(login: str, provider: str, people: Path) -> dict[str, object] | None:
    """Read only a matching account result. A missing grant is never an anonymous read."""
    try:
        state = state_dir()
        grant = grant_for(state, provider, login)
        if grant and grant.name == os.environ.get("LIMN_READINESS_INSTANCE"):
            return outcome(state, grant, people) or {"status": "idle"}
    except ERRORS:
        return None
    return None
