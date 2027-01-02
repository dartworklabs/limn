"""Bind events.jsonl and mention rules to one server run."""

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from limn.collaboration import events
from limn.collaboration.contracts import Notice
from limn.collaboration.event_parse import EventRow
from limn.runtime.documents import Doc
from limn.security import access
from limn.security.access import is_agent_actor

Json = dict[str, object]


@dataclass(frozen=True)
class Notices:
    """The run's event file, recipient facts and clock, with what was read of the file last (cache)."""

    path: Callable[[], Path]
    lock: Callable[[], threading.Lock]
    clock: Callable[[], float]
    stamp: Callable[[], str]
    docs: Callable[[], Sequence[Doc]]
    cache: events.ReadCache = field(default_factory=dict)

    def log(self) -> events.EventLog:
        """Create a log view with this run's shared lock and the one read cache."""
        return events.EventLog(self.path(), self.lock(), self.cache, self.clock, self.stamp)

    def read(self) -> tuple[list[EventRow], events.Signature | None]:
        """Read the current event file through the run's cache."""
        return self.log().read()

    def make_event(self, notice: Notice) -> Json | None:
        """Filter and serialize a completed notice, without knowing pin/thread schemas."""
        return events.make_event(notice, access.LOCAL_ACTOR["login"])

    def emit_events(self, notices: list[Json | None]) -> None:
        """Append committed pin notices and retain the configured recent window."""
        self.log().emit(notices, events.EVENTS_KEEP)

    def since(self, actor: access.Actor, cursor: int | None) -> Json:
        """Select the browser notifications visible to this actor after cursor."""
        rows, _ = self.read()
        me = (actor or {}).get("login")
        return events.events_since(
            rows, None if not me or is_agent_actor(actor) else me, cursor, {doc.key: doc.name for doc in self.docs()}
        )
