"""Public collaboration reads, sinks, and capability assembly."""

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.collaboration import events
from limn.collaboration.contracts import Notice
from limn.collaboration.directory import PeopleDirectory
from limn.collaboration.event_parse import EventRow
from limn.collaboration.notices import Notices
from limn.runtime.documents import Doc
from limn.security import access, people_store as people
from limn.security.people_parse import PersonRow
from limn.web.routes import RouteBundle

Json = dict[str, object]


@dataclass(frozen=True)
class PeopleView:
    """People reads and recording without pin models or storage."""

    _directory: PeopleDirectory

    @classmethod
    def create(
        cls,
        *,
        state: Callable[[], Path],
        people_file: Callable[[], Path],
        lock: Callable[[], threading.Lock],
        seen: Callable[[], people.SeenMemo],
        warning: Callable[[], people.UnreadableWarning],
        participants: Callable[[bool], Sequence[Mapping[str, object]]],
        roles: Callable[[], access.PeopleRoles],
        row_admits: Callable[[str], bool],
        sees: Callable[[str], bool],
        clock: Callable[[], float],
    ) -> "PeopleView":
        """Create a view from the run's people resources and pin facts."""
        return cls(
            PeopleDirectory(state, people_file, lock, seen, warning, participants, roles, row_admits, sees, clock)
        )

    def load(self) -> list[PersonRow] | people.PeopleUnreadable:
        """Load the current people file fail-closed."""
        return self._directory.load()

    def record(self, actor: access.Actor, now: float | None = None, role: access.Role | None = None) -> bool:
        """Record one human visit or role-changing action."""
        return self._directory.record(actor, now, role)

    def known(self, records: Sequence[Mapping[str, object]] | None = None) -> dict[str, people.Candidate]:
        """Return known non-agent people from the file and detached pin facts."""
        return self._directory.known(records)

    def reachable(self, records: Sequence[Mapping[str, object]] | None = None) -> dict[str, people.Candidate]:
        """Return the known people who may see what this run shows."""
        return self._directory.reachable(records)

    def candidates(self) -> list[people.Candidate]:
        """Return current people candidates with roles."""
        return self._directory.candidates()


@dataclass(frozen=True)
class NoticeSink:
    """Create, persist, and read collaboration events."""

    _notices: Notices

    def read(self) -> tuple[list[EventRow], events.Signature | None]:
        """Read recent event rows and their signature."""
        return self._notices.read()

    def make_event(self, notice: Notice) -> Json | None:
        """Create one event from completed input after applying recipient exclusions."""
        return self._notices.make_event(notice)

    def emit_events(self, notices: list[Json | None]) -> None:
        """Persist events after their pin transaction committed."""
        self._notices.emit_events(notices)

    def since(self, actor: access.Actor, cursor: int | None) -> Json:
        """Return events visible to an actor after a cursor."""
        return self._notices.since(actor, cursor)


@dataclass(frozen=True)
class CollaborationSubsystem:
    """The collaboration capability values used by composition."""

    people: PeopleView
    notices: NoticeSink
    routes: RouteBundle


def assemble_collaboration(
    *,
    state: Callable[[], Path],
    people_file: Callable[[], Path],
    people_lock: Callable[[], threading.Lock],
    seen: Callable[[], people.SeenMemo],
    warning: Callable[[], people.UnreadableWarning],
    participants: Callable[[bool], Sequence[Mapping[str, object]]],
    roles: Callable[[], access.PeopleRoles],
    row_admits: Callable[[str], bool],
    sees: Callable[[str], bool],
    events_path: Callable[[], Path],
    events_lock: Callable[[], threading.Lock],
    clock: Callable[[], float],
    stamp: Callable[[], str],
    docs: Callable[[], Sequence[Doc]],
) -> CollaborationSubsystem:
    """Assemble the people view and notice delivery without importing HTTP adapters."""
    people_view = PeopleView.create(
        state=state,
        people_file=people_file,
        lock=people_lock,
        seen=seen,
        warning=warning,
        participants=participants,
        roles=roles,
        row_admits=row_admits,
        sees=sees,
        clock=clock,
    )
    notices = Notices(events_path, events_lock, clock, stamp, docs)
    from limn.collaboration.routes import get

    return CollaborationSubsystem(
        people_view,
        NoticeSink(notices),
        RouteBundle(get=(lambda request: get(request, people_view),)),
    )
