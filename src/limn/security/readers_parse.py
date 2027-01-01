"""A readers.json document (docs/handbook/home.md, §논문을 볼 수 있는 사람): the groups of a home's people, and for each
paper that not everybody may see, who may. A paper that it does not name is open to everybody the home lets in.

A limit that cannot be read must never open a paper, so a document with one entry that is not as it should be is no
readers file at all. A later version that limits in a new way has to take another version number: fields this one does
not know are passed over."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import TypeAlias

from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text

Json: TypeAlias = dict[str, object]
VERSION = 1


@dataclass(frozen=True)
class Group:
    """People of the home under one name. Papers are opened to its id, which a new name leaves as it is."""

    id: str
    name: str
    people: frozenset[str]


@dataclass(frozen=True)
class Readers:
    """Who besides the owners may see a paper: these people, and everybody in the groups of these ids. An id no group
    has lets nobody in."""

    people: frozenset[str]
    groups: frozenset[str]


@dataclass(frozen=True)
class ReaderBook:
    """What readers.json says: every group, and the readers of each paper that is not open to everybody."""

    groups: tuple[Group, ...] = ()
    papers: Mapping[str, Readers] = field(default_factory=dict[str, Readers])

    def group(self, wanted: str) -> Group | None:
        """The group of this id."""
        return next((group for group in self.groups if group.id == wanted), None)

    def chosen(self, readers: Readers) -> frozenset[str]:
        """Everybody these readers are, the people of their groups included."""
        return readers.people.union(*(group.people for group in self.groups if group.id in readers.groups))

    def lets_in(self, paper: str, login: str | None) -> bool:
        """Whether a person who is no owner may see the paper; None is nobody in particular."""
        readers = self.papers.get(paper)
        return readers is None or (login is not None and login in self.chosen(readers))

    def with_readers(self, paper: str, readers: Readers | None) -> "ReaderBook":
        """The same with these readers for the paper, or with none named, which opens it to everybody."""
        others = {one: held for one, held in self.papers.items() if one != paper}
        return replace(self, papers=others if readers is None else {**others, paper: readers})


@dataclass(frozen=True)
class ReadersUnusable:
    """readers.json is there and cannot be used; reason names the file and why. Only owners see a paper meanwhile, for
    nobody can tell which ones are limited."""

    reason: str


def _logins(value: object) -> frozenset[str] | None:
    """A list of texts as a set, None for anything else."""
    if not is_list(value):
        return None
    texts = [one for one in value if is_text(one) and one]
    return frozenset(texts) if len(texts) == len(value) else None


def _group(entry: object) -> Group | None:
    """One group, None when it is none."""
    if not is_object(entry):
        return None
    wanted, name, people = entry.get("id"), entry.get("name"), _logins(entry.get("people"))
    if not is_text(wanted) or not wanted or not is_text(name) or not name or people is None:
        return None
    return Group(wanted, name, people)


def _readers(entry: object) -> Readers | None:
    """The readers of one paper, None when they are not told."""
    if not is_object(entry):
        return None
    people, groups = _logins(entry.get("people")), _logins(entry.get("groups"))
    return None if people is None or groups is None else Readers(people, groups)


def readers_in(document: object) -> ReaderBook | None:
    """A parsed readers.json; None when it cannot be used."""
    if not is_object(document) or type(document.get("version")) is not int or document["version"] != VERSION:
        return None
    listed, limited = document.get("groups"), document.get("papers")
    if not is_list(listed) or not is_object(limited):
        return None
    groups = [group for group in map(_group, listed) if group is not None]
    papers = {paper: readers for paper, entry in limited.items() if (readers := _readers(entry)) is not None}
    if len(groups) != len(listed) or len(papers) != len(limited) or len({one.id for one in groups}) != len(groups):
        return None
    return ReaderBook(tuple(groups), papers)


def document_of(book: ReaderBook) -> Json:
    """The document that readers_in reads as book."""
    return {
        "version": VERSION,
        "groups": [{"id": one.id, "name": one.name, "people": sorted(one.people)} for one in book.groups],
        "papers": {
            paper: {"people": sorted(readers.people), "groups": sorted(readers.groups)}
            for paper, readers in book.papers.items()
        },
    }
