"""The people of a home over HTTP (docs/handbook/home.md, §사람과 그룹): who is let in, the groups they are in, and who
sees a paper that not everybody may see. Only owners change people and groups; who sees a paper is changed by an owner
or by the editor who added it."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from limn.home.contracts import CannotDo, Everybody
from limn.home.front_http import HomeRequest, HomeRoute, editors, owners
from limn.home.papers_answer import Json, Reader, may_choose_readers
from limn.home.readers_service import NOT_YOURS, PEOPLE_UNUSABLE, UNUSABLE, Adder, PaperReaders, why_not
from limn.home.request_parse import group_request, readers_request
from limn.home.values import GroupId, Login, PaperId, Papers
from limn.security.http import MemberDesk
from limn.security.people_parse import PersonRow
from limn.security.readers_parse import Group, ReaderBook, Readers, ReadersUnusable
from limn.security.readers_service import NameTaken, NoSuchGroup, NoSuchPerson, PeopleUnknown
from limn.security.values import role_value
from limn.web.answers import accepted
from limn.web.reply import Reply, json_reply

DONE: Json = {"ok": True}


@dataclass(frozen=True)
class PeopleParts:
    """What these routes answer from. rows are the people of the home, None while their list cannot be used; desk changes
    them in somebody's name; readers says who sees which paper and changes it; papers is the home's list; neighbours
    names people who are not on the list and might be added; left is called when somebody was taken off it."""

    rows: Callable[[], Sequence[PersonRow] | None]
    desk: Callable[[Login], MemberDesk]
    readers: PaperReaders
    papers: Callable[[], Papers]
    neighbours: Callable[[frozenset[str]], Sequence[Mapping[str, object]]]
    left: Callable[[], object]


def _login(asked: HomeRequest) -> Login:
    """The login of who asks."""
    return Login(asked.principal.actor["login"])


def _person(row: PersonRow) -> Json:
    """One person of the list."""
    login = row["login"]
    return {
        "login": login,
        "name": row.get("name") or login,
        "role": role_value(row.get("role")),
        "picture": row.get("pic"),
        "last_seen": row.get("last_seen"),
    }


def _group(group: Group) -> Json:
    """One group."""
    return {"id": group.id, "name": group.name, "people": sorted(group.people)}


def readers_fields(readers: Readers | None) -> Json | None:
    """The people and groups that see a paper besides the owners, None for everybody."""
    return None if readers is None else {"people": sorted(readers.people), "groups": sorted(readers.groups)}


@dataclass(frozen=True)
class PeopleAnswers:
    """One method for each route."""

    parts: PeopleParts

    def _book(self) -> ReaderBook | CannotDo:
        """Who may see what now."""
        match self.parts.readers.book():
            case ReadersUnusable():
                return UNUSABLE
            case ReaderBook() as book:
                return book

    def people(self, asked: HomeRequest) -> Reply | CannotDo:
        """GET /api/people: whom an editor can choose from, and for an owner whom else they might let in."""
        rows, owns = self.parts.rows(), asked.sight.owns
        if rows is None:
            return PEOPLE_UNUSABLE
        match self._book():
            case CannotDo() as why:
                return why
            case ReaderBook(groups=groups, papers=limited):
                pass
        used = [group for readers in limited.values() for group in readers.groups]
        lines = [{**_group(one), **({"papers": used.count(one.id)} if owns else {})} for one in groups]
        there = frozenset(row["login"] for row in rows)
        return json_reply(
            {
                "people": [_person(row) for row in rows],
                "groups": lines,
                "neighbours": list(self.parts.neighbours(there)) if owns else [],
                "can": {"change": owns},
            }
        )

    def add(self, asked: HomeRequest) -> Reply:
        """POST /api/people/add."""
        return json_reply(self.parts.desk(_login(asked)).add(asked.body))

    def role(self, asked: HomeRequest) -> Reply:
        """POST /api/people/role."""
        return json_reply(self.parts.desk(_login(asked)).give_role(asked.body))

    def remove(self, asked: HomeRequest) -> Reply:
        """POST /api/people/remove. Their agents, and every choice that names them, end with it."""
        said = self.parts.desk(_login(asked)).remove(asked.body)
        self.parts.left()
        return json_reply(said)

    # ------------------------------------------------------------ groups

    def _said(
        self, outcome: Group | NoSuchPerson | NoSuchGroup | NameTaken | PeopleUnknown | ReadersUnusable
    ) -> Reply | CannotDo:
        """The group as it is now, or why nothing was changed."""
        match outcome:
            case Group() as group:
                return json_reply({"ok": True, "group": _group(group)})
            case (NoSuchPerson() | NoSuchGroup() | NameTaken() | PeopleUnknown() | ReadersUnusable()) as refused:
                return why_not(refused)

    def add_group(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/groups/add."""
        wanted = accepted(group_request(asked.body))
        people = frozenset[str](wanted.people)
        return self._said(self.parts.readers.change.add_group(wanted.name, people, asked.principal.actor))

    def change_group(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/groups/<id>/change."""
        wanted = accepted(group_request(asked.body))
        people, by = frozenset[str](wanted.people), asked.principal.actor
        return self._said(self.parts.readers.change.change_group(asked.id, wanted.name, people, by))

    def remove_group(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/groups/<id>/remove. A paper it was chosen for stays closed to the others."""
        return self._said(self.parts.readers.change.remove_group(GroupId(asked.id), asked.principal.actor))

    # ------------------------------------------------------------ one paper's readers

    def _refused(self, asked: HomeRequest) -> CannotDo | None:
        """Why this person may not choose who sees the paper, which is on the list and in their sight."""
        paper = self.parts.papers().named(PaperId(asked.id))
        reader = Reader(_login(asked), True, asked.sight.owns)
        return None if paper is not None and may_choose_readers(paper, reader) else NOT_YOURS

    def readers(self, asked: HomeRequest) -> Reply | CannotDo:
        """GET /api/papers/<id>/readers. shared says whether another paper on the list shows the same files: whoever
        sees that one can read this one's sources there. unread tells an owner that the paper's folder does not say which
        repository it is a clone of, which closes every repository to the editors who may not see the paper."""
        if (refused := self._refused(asked)) is not None:
            return refused
        match self._book():
            case CannotDo() as why:
                return why
            case ReaderBook(papers=limited):
                pass
        papers = self.parts.papers()
        paper = papers.named(PaperId(asked.id))
        shared = paper is not None and any(
            one.id != paper.id and asked.sight.sees(one.id) and self.parts.readers.surely_shares(one, paper)
            for one in papers.listed
        )
        unread = asked.sight.owns and paper is not None and self.parts.readers.unread(paper)
        return json_reply({"readers": readers_fields(limited.get(asked.id)), "shared": shared, "unread": unread})

    def choose(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/<id>/readers."""
        if (refused := self._refused(asked)) is not None:
            return refused
        wanted = accepted(readers_request(asked.body, Everybody()))
        why = self.parts.readers.set(PaperId(asked.id), Adder(_login(asked), asked.sight, wanted))
        return json_reply(DONE) if why is None else why


def people_routes(answers: PeopleAnswers) -> tuple[HomeRoute, ...]:
    """The paths of this module."""
    return (
        HomeRoute("GET", "/api/people", None, editors, answers.people),
        HomeRoute("POST", "/api/people/add", None, owners, answers.add),
        HomeRoute("POST", "/api/people/role", None, owners, answers.role),
        HomeRoute("POST", "/api/people/remove", None, owners, answers.remove),
        HomeRoute("POST", "/api/groups/add", None, owners, answers.add_group),
        HomeRoute("POST", "/api/groups/", "/change", owners, answers.change_group),
        HomeRoute("POST", "/api/groups/", "/remove", owners, answers.remove_group),
        HomeRoute("GET", "/api/papers/", "/readers", editors, answers.readers),
        HomeRoute("POST", "/api/papers/", "/readers", editors, answers.choose),
    )
