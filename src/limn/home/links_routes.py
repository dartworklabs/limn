"""The links of the list over HTTP (docs/handbook/home.md, §HTTP). Owners alone put one there: everybody else follows it
on their word."""

from dataclasses import dataclass

from limn.home.contracts import CannotDo, Everybody
from limn.home.front_http import HomeRequest, HomeRoute, owners
from limn.home.links_service import NO_LINK, LinkDesk
from limn.home.papers_answer import Json
from limn.home.people_routes import readers_fields
from limn.home.readers_service import UNUSABLE, Adder
from limn.home.request_parse import link_request, readers_request
from limn.home.values import Link, LinkId, Login, PaperId
from limn.security.readers_parse import ReaderBook, ReadersUnusable
from limn.security.readers_service import Sight
from limn.web.answers import accepted
from limn.web.reply import Reply, json_reply

DONE: Json = {"ok": True}


def _login(asked: HomeRequest) -> Login:
    """The login of who asks."""
    return Login(asked.principal.actor["login"])


def _wanted(asked: HomeRequest) -> LinkId:
    """The id the path names."""
    return LinkId(PaperId(asked.id))


@dataclass(frozen=True)
class LinkAnswers:
    """One method for each route, and the links' part of the list."""

    desk: LinkDesk

    def _line(self, link: Link, owns: bool) -> Json:
        """One line of the list."""
        return {
            "id": link.id,
            "title": link.title,
            "address": link.address,
            "seen_by": self.desk.readers.seen_by(link.id),
            "can": {"readers": owns, "remove": owns},
        }

    def lines(self, sight: Sight, owns: bool) -> list[Json]:
        """Those that whoever asks may see, and no word of the others. owns is for a person, never for an agent."""
        return [self._line(link, owns) for link in self.desk.listed() if sight.sees(link.id)]

    def add(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/links/add."""
        wanted = accepted(link_request(asked.body))
        match self.desk.add(wanted.title, wanted.address, Adder(_login(asked), asked.sight, wanted.readers)):
            case CannotDo() as why:
                return why
            case Link() as link:
                return json_reply({"ok": True, "link": self._line(link, True)})

    def remove(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/links/<id>/remove."""
        why = self.desk.remove(_wanted(asked), _login(asked))
        return json_reply(DONE) if why is None else why

    def readers(self, asked: HomeRequest) -> Reply | CannotDo:
        """GET /api/links/<id>/readers."""
        if self.desk.named(_wanted(asked)) is None:
            return NO_LINK
        match self.desk.readers.book():
            case ReadersUnusable():
                return UNUSABLE
            case ReaderBook(papers=limited):
                return json_reply({"readers": readers_fields(limited.get(asked.id))})

    def choose(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/links/<id>/readers."""
        link = self.desk.named(_wanted(asked))
        if link is None:
            return NO_LINK
        wanted = accepted(readers_request(asked.body, Everybody()))
        why = self.desk.readers.set(link.id, Adder(_login(asked), asked.sight, wanted))
        return json_reply(DONE) if why is None else why


def link_routes(answers: LinkAnswers) -> tuple[HomeRoute, ...]:
    """The paths of this module."""
    one = "/api/links/"
    return (
        HomeRoute("POST", "/api/links/add", None, owners, answers.add),
        HomeRoute("POST", one, "/remove", owners, answers.remove),
        HomeRoute("GET", one, "/readers", owners, answers.readers),
        HomeRoute("POST", one, "/readers", owners, answers.choose),
    )
