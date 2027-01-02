"""Bind people.json, current pins and roles for people visible to one run."""

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.platform.effects import require_writer
from limn.security import access, people_store as people
from limn.security.access import is_agent_actor
from limn.security.people_parse import PersonRow


@dataclass(frozen=True)
class PeopleDirectory:
    """The run's people file, write memo, candidate sources and role lookup. sees is whether a person may see the paper
    this run shows: who may not is nobody to mention or to hand a pin to."""

    state: Callable[[], Path]
    people_file: Callable[[], Path]
    lock: Callable[[], threading.Lock]
    seen: Callable[[], people.SeenMemo]
    warning: Callable[[], people.UnreadableWarning]
    participants: Callable[[bool], Sequence[Mapping[str, object]]]
    roles: Callable[[], access.PeopleRoles]
    row_admits: Callable[[str], bool]
    sees: Callable[[str], bool]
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
        """Record a human after a real change; read scopes and local/token agents cannot record people. Where a
        row is what lets the person in, the write updates an existing one and creates none (people.record_person)."""
        require_writer()
        login = actor.get("login")
        if not login or is_agent_actor(actor):
            return False
        return people.record_person(
            self.book(), actor, self.clock() if now is None else now, role, access.DEFAULT_ROLE, self.row_admits
        )

    def known(self, records: Sequence[Mapping[str, object]] | None = None) -> dict[str, people.Candidate]:
        """People from people.json and pin actors, excluding agents."""
        listed = self.load()
        rows = [] if isinstance(listed, people.PeopleUnreadable) else listed
        on = records if records is not None else self.participants(False)
        return people.known_people(rows, on, is_agent_actor)

    def reachable(self, records: Sequence[Mapping[str, object]] | None = None) -> dict[str, people.Candidate]:
        """The known people who may see the paper: whom a pin can be handed to, or a note can mention."""
        return {login: one for login, one in self.known(records).items() if self.sees(login)}

    def candidates(self) -> list[people.Candidate]:
        """Read roles first, then resynchronize pins and order the candidates."""
        roles = self.roles()
        return people.candidates(
            self.reachable(self.participants(True)), lambda login: access.person_role(roles, login)
        )
