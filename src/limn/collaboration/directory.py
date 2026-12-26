"""Bind people.json, current pins and roles for people visible to one run."""

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.platform.effects import require_writer
from limn.security import access, people_store as people
from limn.security.access import is_agent_actor
from limn.security.people_parse import PersonRow
from limn.security.values import ManagedAccess


@dataclass(frozen=True)
class PeopleDirectory:
    """The run's people file, write memo, candidate sources and role lookup."""

    state: Callable[[], Path]
    people_file: Callable[[], Path]
    lock: Callable[[], threading.Lock]
    seen: Callable[[], people.SeenMemo]
    warning: Callable[[], people.UnreadableWarning]
    participants: Callable[[bool], Sequence[Mapping[str, object]]]
    roles: Callable[[], access.PeopleRoles]
    managed: Callable[[], ManagedAccess]
    clock: Callable[[], float]

    def book(self) -> people.PeopleBook:
        """The current file path and this run's shared lock, memo and warning."""
        return people.PeopleBook(self.state(), self.lock(), self.seen(), self.warning())

    def load(self) -> list[PersonRow] | people.PeopleUnreadable:
        """Read the current people file and warn once per breakage."""
        path = self.people_file()
        rows = people.load_people(path)
        self.warning().note(path, rows)
        return rows

    def record(self, actor: access.Actor, now: float | None = None, role: access.Role | None = None) -> bool:
        """Record a human after a real change; read scopes and local/token agents cannot record people. While the
        access flag is on, the write updates an existing row and creates none (people.record_person)."""
        require_writer()
        login = actor.get("login")
        if not login or is_agent_actor(actor):
            return False
        return people.record_person(
            self.book(), actor, self.clock() if now is None else now, role, access.DEFAULT_ROLE, self.managed
        )

    def known(self, records: Sequence[Mapping[str, object]] | None = None) -> dict[str, people.Candidate]:
        """People from people.json and pin actors, excluding agents."""
        listed = self.load()
        rows = [] if isinstance(listed, people.PeopleUnreadable) else listed
        on = records if records is not None else self.participants(False)
        return people.known_people(rows, on, is_agent_actor)

    def candidates(self) -> list[people.Candidate]:
        """Read roles first, then resynchronize pins and order the candidates."""
        roles = self.roles()
        return people.candidates(self.known(self.participants(True)), lambda login: access.person_role(roles, login))
