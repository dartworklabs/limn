"""Who may see which paper of a home, and the changes of that (docs/handbook/home.md, §논문을 볼 수 있는 사람).

Sight is the one place that decides it: the door of the home, the door of the paper's own server and the list all ask it.
Whether somebody may change who sees a paper is the home's to decide, before it calls Readership."""

import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeAlias

from limn.security.readers_parse import Group, ReaderBook, Readers, ReadersUnusable
from limn.security.readers_store import change_readers

By: TypeAlias = Mapping[str, object]


@dataclass(frozen=True)
class Sight:
    """What one person may see of a home's papers, or an agent that stands for them. An owner sees all. login is None for
    a token nobody stands for, which sees what is open to everybody and, made for one paper only, that paper."""

    book: ReaderBook | ReadersUnusable
    owns: bool
    login: str | None
    only: str | None = None

    def sees(self, paper: str) -> bool:
        """Whether the paper is there for them at all."""
        if self.owns or (self.login is None and self.only == paper):
            return True
        match self.book:
            case ReadersUnusable():
                return False
            case ReaderBook() as book:
                return book.lets_in(paper, self.login)


@dataclass(frozen=True)
class NoSuchPerson:
    """Somebody who was chosen is not on the list of people."""

    login: str


@dataclass(frozen=True)
class NoSuchGroup:
    """A group that was named is not there."""


@dataclass(frozen=True)
class NameTaken:
    """Another group has this name."""

    name: str


@dataclass(frozen=True)
class PeopleUnknown:
    """The list of people cannot be used, so nobody can be chosen from it."""


NotChanged: TypeAlias = NoSuchPerson | NoSuchGroup | NameTaken | PeopleUnknown | ReadersUnusable


@dataclass(frozen=True)
class Readership:
    """Changes readers.json in folder. members are the logins on the list of people now with their roles,
    None while it cannot be used; record writes down an action of limn.security.audit, who did it and to what."""

    folder: Path
    members: Callable[[], Mapping[str, str] | None]
    record: Callable[[str, By, Mapping[str, object]], object]

    def _unlisted(self, people: frozenset[str]) -> NoSuchPerson | PeopleUnknown | None:
        """Why these cannot be chosen: one of them is not on the list."""
        members = self.members()
        if members is None:
            return PeopleUnknown()
        return next((NoSuchPerson(login) for login in sorted(people) if login not in members), None)

    def set_readers(self, paper: str, readers: Readers | None, by: By) -> NotChanged | None:
        """Let only these see the paper, or everybody for None."""

        def step(book: ReaderBook) -> tuple[ReaderBook, NotChanged | bool]:
            """The book with them, and whether that is a change."""
            if readers is not None:
                if (refused := self._unlisted(readers.people)) is not None:
                    return book, refused
                if any(book.group(wanted) is None for wanted in readers.groups):
                    return book, NoSuchGroup()
            return book.with_readers(paper, readers), book.papers.get(paper) != readers

        match change_readers(self.folder, step):
            case bool() as changed:
                pass
            case (NoSuchPerson() | NoSuchGroup() | NameTaken() | PeopleUnknown() | ReadersUnusable()) as refused:
                return refused
        if changed:
            named = None if readers is None else {"people": sorted(readers.people), "groups": sorted(readers.groups)}
            self.record("paper_readers", by, {"paper": paper, "readers": named})
        return None

    def add_group(self, name: str, people: frozenset[str], by: By) -> Group | NotChanged:
        """A new group of these people."""
        group = Group(secrets.token_hex(6), name, people)
        return self._put_group("group_added", group, by, lambda book: (*book.groups, group))

    def change_group(self, wanted: str, name: str, people: frozenset[str], by: By) -> Group | NotChanged:
        """Give a group this name and these people, whatever it had."""
        group = Group(wanted, name, people)

        def placed(book: ReaderBook) -> tuple[Group, ...] | None:
            """The groups with this one in the place of the one of its id."""
            if book.group(wanted) is None:
                return None
            return tuple(group if one.id == wanted else one for one in book.groups)

        return self._put_group("group_changed", group, by, placed)

    def _put_group(
        self,
        action: str,
        group: Group,
        by: By,
        placed: Callable[[ReaderBook], tuple[Group, ...] | None],
    ) -> Group | NotChanged:
        """Write the groups that placed answers, which are None when the one to change is not there."""

        def step(book: ReaderBook) -> tuple[ReaderBook, Group | NotChanged]:
            """The book with the group, or why not."""
            groups = placed(book)
            if groups is None:
                return book, NoSuchGroup()
            if (refused := self._unlisted(group.people)) is not None:
                return book, refused
            if any(one.name.casefold() == group.name.casefold() and one.id != group.id for one in groups):
                return book, NameTaken(group.name)
            return replace(book, groups=groups), group

        return self._said(action, change_readers(self.folder, step), by)

    def remove_group(self, wanted: str, by: By) -> Group | NotChanged:
        """Take a group away. A paper that was open to it stays closed to everybody who was not chosen otherwise."""

        def step(book: ReaderBook) -> tuple[ReaderBook, Group | NotChanged]:
            """The book without the group, and without its id in any paper's readers."""
            gone = book.group(wanted)
            if gone is None:
                return book, NoSuchGroup()
            papers = {one: replace(held, groups=held.groups - {wanted}) for one, held in book.papers.items()}
            return ReaderBook(tuple(one for one in book.groups if one.id != wanted), papers), gone

        return self._said("group_removed", change_readers(self.folder, step), by)

    def forget_who_left(self) -> ReadersUnusable | None:
        """Take everybody who is not on the list of people out of every group and every paper's readers: one who comes
        back some day starts with what is open to everybody. Nothing changes while the list cannot be used or names no owner:
        it is not whole then."""

        def step(book: ReaderBook) -> tuple[ReaderBook, None]:
            """The book with nobody else."""
            members = self.members()
            if members is None or "owner" not in members.values():
                return book, None
            there = frozenset(members)
            groups = tuple(replace(one, people=one.people & there) for one in book.groups)
            papers = {one: replace(held, people=held.people & there) for one, held in book.papers.items()}
            return ReaderBook(groups, papers), None

        return change_readers(self.folder, step)

    def _said(self, action: str, outcome: Group | NotChanged, by: By) -> Group | NotChanged:
        """Write down what was done to a group, and pass it on."""
        match outcome:
            case Group(id=wanted, name=name, people=people):
                self.record(action, by, {"group": wanted, "name": name, "people": sorted(people)})
            case NoSuchPerson() | NoSuchGroup() | NameTaken() | PeopleUnknown() | ReadersUnusable():
                pass
        return outcome
