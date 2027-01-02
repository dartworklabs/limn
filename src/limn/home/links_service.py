"""The other Limns on a home's list (docs/handbook/home.md, §바로가기): an address with a name, and who of the home is
shown it. What is behind the address stays with whoever runs it, who also decides who comes in there. The home asks it
nothing."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from limn.home.contracts import CannotDo, Chosen, Everybody, NotSaid
from limn.home.links_store import LinksUnusable, change_links, read_links
from limn.home.readers_service import Adder, PaperReaders
from limn.home.values import Link, LinkId, Links, Login, Moment, PaperId, ReasonCode, Title, Url, Words

NO_LINK = CannotDo(ReasonCode("no_such_link"), Words("없는 바로가기입니다. 화면을 새로 고친 뒤 다시 하세요."))
UNUSABLE = CannotDo(
    ReasonCode("links_unusable"),
    Words("바로가기를 적은 파일을 읽을 수 없어 바꾸지 못했습니다. 이 서버의 관리자에게 알리세요."),
)


class _Listed(Exception):
    """The address is on the list already, on its way out of a change."""


def _plain(address: Url) -> str:
    """An address as it is compared: a slash at its end makes it no other one."""
    return address.rstrip("/")


@dataclass(frozen=True)
class LinkDesk:
    """The links of the home in the folder data. readers keeps who sees each, by its id as for a paper; taken says
    whether a paper has an id."""

    data: Path
    readers: PaperReaders
    taken: Callable[[LinkId], bool]
    now: Callable[[], Moment]
    say: Callable[[str], None]
    _warned: list[str] = field(default_factory=list[str])

    def listed(self) -> tuple[Link, ...]:
        """Every link, and not one while the file cannot be used, which the log says once: the papers are shown without them."""
        try:
            read = read_links(self.data)
        except LinksUnusable as error:
            if self._warned != [str(error)]:
                self._warned[:] = [str(error)]
                self.say("warning: %s - the list shows no links until it is fixed" % error)
            return ()
        self._warned.clear()
        return read.listed

    def named(self, wanted: LinkId) -> Link | None:
        """The link of this id."""
        return next((link for link in self.listed() if link.id == wanted), None)

    def _new_id(self) -> LinkId:
        """An id that no paper and no link has."""
        there = {link.id for link in self.listed()}
        while True:
            fresh = LinkId(PaperId("link-" + secrets.token_hex(4)))
            if fresh not in there and not self.taken(fresh):
                return fresh

    def add(self, title: Title, address: Url, adder: Adder) -> Link | CannotDo:
        """Put an address on the list. Who sees it is written down first, so that nobody else ever does."""
        link = Link(self._new_id(), title, address, adder.login, self.now())

        def step(links: Links) -> Links:
            """The links with this one at the end."""
            if any(_plain(one.address) == _plain(address) for one in links.listed):
                raise _Listed
            return replace(links, listed=(*links.listed, link))

        match adder.choice():
            case Chosen():
                if (refused := self.readers.set(link.id, adder)) is not None:
                    return refused
            case Everybody() | NotSaid():
                pass
        try:
            change_links(self.data, step)
        except _Listed:
            self._open(link, adder.login)
            return CannotDo(ReasonCode("link_exists"), Words("이미 목록에 있는 주소입니다: %s" % address))
        except LinksUnusable:
            self._open(link, adder.login)
            return UNUSABLE
        return link

    def remove(self, wanted: LinkId, login: Login) -> CannotDo | None:
        """Take a link off the list, and then what was written of who sees it."""
        gone: list[Link] = []

        def step(links: Links) -> Links:
            """The links without it."""
            gone.extend(one for one in links.listed if one.id == wanted)
            return replace(links, listed=tuple(one for one in links.listed if one.id != wanted))

        try:
            change_links(self.data, step)
        except LinksUnusable:
            return UNUSABLE
        for link in gone:
            self._open(link, login)
        return None if gone else NO_LINK

    def _open(self, link: Link, login: Login) -> None:
        """Forget who saw a link that is not on the list. Words that stay behind name an id nothing has."""
        if self.readers.limits(link.id):
            self.readers.set(link.id, Adder(login, None, Everybody()))
