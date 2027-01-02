"""Carry out one tool call with the HTTP API of a home, and say what came of it: for `limn mcp` the homes its computer is
connected to, for a home's own MCP address that home."""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Protocol, TypeAlias

from limn.connect.address_parse import BadAddress, paper_reference
from limn.connect.checkout_service import NoCheckout
from limn.connect.home_answer_parse import ListedPaper, NotAHome, papers_answer, refusal_answer
from limn.connect.home_call_service import AnswerLost, Asked, ForeignListener, NotReached, Reached, TooLong
from limn.connect.paper_rules import NoPaper, OnePaper, SeveralPapers, paper_here
from limn.connect.pin_answer_parse import (
    Changed,
    NoSuchPin,
    NotPins,
    PinPage,
    change_answer,
    pin_answer,
    pins_answer,
    refused_pin,
)
from limn.connect.remote_parse import repository_named
from limn.connect.tools_parse import (
    MATERIAL,
    ClaimPin,
    ClosePin,
    ListPapers,
    ListPins,
    OfRepository,
    ReadPin,
    ReplyToPin,
    ToolCall,
    WhichPaper,
)
from limn.connect.values import AgentToken, Checkout, HomeAddress, PaperAt, TokenText
from limn.platform.private_token import NoTokenFile, RefusedTokenFile, StoredToken
from limn.platform.server_call import Answer

_MOST = 32_000_000  # bytes of one answer: the list of a paper with many pins and their boxes
_CLOSE_PATIENCE = 900.0  # a close may wait for the build of a figure
_CONNECT = "limn connect <address> --code <code>, which the home shows under [에이전트 연결] (Connect agent)"


@dataclass(frozen=True)
class Said:
    """What the call gave, as text for the agent."""

    text: str


@dataclass(frozen=True)
class Failed:
    """Why the call did nothing, or may have, as text for the agent."""

    text: str


Outcome: TypeAlias = Said | Failed


class Links(Protocol):
    """The homes the tools may ask, each with its token."""

    def homes(self) -> Sequence[HomeAddress]:
        """Their addresses."""
        ...

    def read(self, home: HomeAddress) -> StoredToken | NoTokenFile | RefusedTokenFile:
        """The token for a home."""
        ...


class Line(Protocol):
    """How a home is asked."""

    def ask(
        self,
        home: HomeAddress,
        method: str,
        path: str,
        token: AgentToken | None = None,
        body: Mapping[str, object] | None = None,
        patience: float = 30.0,
        most: int = 2_000_000,
    ) -> Asked:
        """Send one request."""
        ...


@dataclass(frozen=True)
class Wording:
    """What differs in the answers between a computer with connected homes and a home that answers for itself. The two
    with a %s take the address of a home."""

    unknown_home: str
    expired: str
    no_repository: str
    no_paper: str


ON_A_COMPUTER = Wording(
    "%s is not connected on this computer. Ask the user to run " + _CONNECT + ".",
    "%s does not accept this computer's token any more. Ask the user to connect again: " + _CONNECT + ".",
    "The working directory is not in a git clone whose `origin` is on GitHub, so name the `paper`.",
    "No connected home has a paper of this working directory's repository, so name the `paper`.",
)


@dataclass
class PinCalls:
    """The homes as the tools see them. `used` holds each token that was read, so that the caller can keep it out of
    whatever it writes."""

    links: Links
    line: Line
    checkout: Callable[[], Checkout | NoCheckout]
    wording: Wording = ON_A_COMPUTER
    used: set[str] = field(default_factory=set, repr=False)

    def run(self, call: ToolCall) -> Outcome:
        """Do one call. A write is sent once: the API has no key that would make a second try safe."""
        match call:
            case ListPapers():
                return self._list_papers()
            case ListPins() | ReadPin() | ClaimPin() | ReplyToPin() | ClosePin():
                at = self._paper(call.paper)
                match at:
                    case Failed():
                        return at
                    case PaperAt():
                        return self._at_paper(call, at)

    def _at_paper(self, call: ListPins | ReadPin | ClaimPin | ReplyToPin | ClosePin, at: PaperAt) -> Outcome:
        """Do a call whose paper is known."""
        match call:
            case ListPins(_, document, after):
                return self._list_pins(at, document, after)
            case ReadPin(_, pin):
                return self._read_pin(at, pin)
            case ClaimPin(_, pin, base_rev, minutes):
                made = self._change(at, pin, "claim", {"eta_min": minutes, "base_rev": base_rev})
                match made:
                    case Said(text):
                        return Said(self._where_to_push(at) + text)
                    case Failed():
                        return made
            case ReplyToPin(_, pin, text):
                return self._change(at, pin, "reply", {"text": text, "reopen": False})
            case ClosePin(_, pin, base_rev, reply, ref, changes):
                body: dict[str, object] = {"reply": reply, "base_rev": base_rev, "review": True}
                if ref is not None:
                    body["ref"] = ref
                if changes:
                    body["changes"] = list(changes)
                return self._change(at, pin, "close", body, reply)

    def _token(self, home: HomeAddress) -> AgentToken | Failed:
        """The token of a home, or why there is none to send."""
        match self.links.read(home):
            case StoredToken(value):
                self.used.add(value)
                return AgentToken(TokenText(value))
            case NoTokenFile():
                return Failed(self.wording.unknown_home % home.url())
            case RefusedTokenFile(why):
                return Failed("The token of %s is not used: %s" % (home.url(), why))

    def _ask(
        self,
        home: HomeAddress,
        method: str,
        path: str,
        body: Mapping[str, object] | None = None,
        patience: float = 60.0,
    ) -> Answer | Failed:
        """One request with the home's token. Any answer but a success of the home is told apart here or, when it is about
        the pin, by the caller."""
        token = self._token(home)
        match token:
            case Failed():
                return token
            case AgentToken():
                asked = self.line.ask(home, method, path, token, body, patience, _MOST)
        match asked:
            case NotReached(why):
                return Failed("%s could not be reached (%s). Nothing was sent." % (home.url(), why))
            case AnswerLost(why) if body is not None:
                return Failed(
                    "%s gave no whole answer (%s). The change may have been made or may still be: read the pin again "
                    "before you decide, and do not send the same again before that." % (home.url(), why)
                )
            case AnswerLost(why):
                return Failed("%s gave no whole answer (%s). Try again." % (home.url(), why))
            case ForeignListener(port):
                return Failed("Port %d of this computer is not served by this account, so nothing was sent." % port)
            case TooLong():
                return Failed("%s answered with more than can be read here." % home.url())
            case Reached(answer) if 300 <= answer.status < 400:
                return Failed("%s redirects to another address, which gets no token." % home.url())
            case Reached(answer) if answer.status == 401:
                return Failed(self.wording.expired % home.url())
            case Reached(answer):
                return answer

    def _papers(self, home: HomeAddress) -> tuple[ListedPaper, ...] | Failed:
        """The papers of one home."""
        answer = self._ask(home, "GET", "/api/papers")
        match answer:
            case Failed():
                return answer
            case Answer(status, body) if status == 200:
                found = papers_answer(body, home)
                match found:
                    case NotAHome():
                        return Failed("%s did not answer as a Limn home." % home.url())
                    case tuple():
                        return found
            case Answer():
                return Failed(_refusal(answer, home.url()))

    def _every_paper(self) -> tuple[list[ListedPaper], list[Failed]] | Failed:
        """The papers of all connected homes, and why some of the homes gave none."""
        homes = self.links.homes()
        if not homes:
            return Failed("No Limn home is connected on this computer. Ask the user to run %s." % _CONNECT)
        papers: list[ListedPaper] = []
        silent: list[Failed] = []
        for home in homes:
            found = self._papers(home)
            match found:
                case Failed():
                    silent.append(found)
                case tuple():
                    papers.extend(found)
        return papers, silent

    def _list_papers(self) -> Outcome:
        """list_papers."""
        every = self._every_paper()
        match every:
            case Failed():
                return every
            case (papers, silent):
                pass
        if silent and not papers:
            return Failed("\n".join(one.text for one in silent))
        meant = self._meant(papers, self.checkout())
        rows = [{**paper.shown, **({"here": True} if meant == OnePaper(paper.known) else {})} for paper in papers]
        lines = [_written({"papers": rows}), *(one.text for one in silent)]
        return Said("\n".join(lines))

    @staticmethod
    def _meant(
        papers: Sequence[ListedPaper], where: Checkout | NoCheckout
    ) -> OnePaper | NoPaper | SeveralPapers | NoCheckout:
        """The paper of a checkout."""
        match where:
            case NoCheckout():
                return where
            case Checkout():
                return paper_here([paper.known for paper in papers], where)

    def _where_to_push(self, at: PaperAt) -> str:
        """A line for whoever is about to edit: the branch a change must reach before people see it. Empty for a paper
        read from a folder, and when the home does not say."""
        papers = self._papers(at.home)
        match papers:
            case Failed():
                return ""
            case tuple():
                shown = [paper.shown for paper in papers if paper.known.at == at]
        if not shown or shown[0].get("source") != "github":
            return ""
        return (
            "This paper is read from the branch %s of %s on GitHub. Push your commit to that branch before you close "
            "the pin: until then nobody sees the change.\n" % (shown[0].get("branch"), shown[0].get("repository"))
        )

    def _paper(self, which: WhichPaper) -> PaperAt | Failed:
        """The paper a call is about: the one it names, or the one of its repository or of the working directory. A guess
        could close a pin of another paper, so whatever leaves a doubt is answered with the choice."""
        match which:
            case None:
                return self._paper_of(self.checkout())
            case OfRepository(remote):
                named = repository_named(remote)
                return self._paper_of(NoCheckout() if named is None else Checkout(named, PurePosixPath(".")))
            case str():
                return self._paper_named(which)

    def _paper_named(self, name: str) -> PaperAt | Failed:
        """The paper of an id or an address."""
        reference = paper_reference(name)
        match reference:
            case BadAddress(why):
                return Failed("`paper`: %s." % why)
            case PaperAt():
                return reference
            case str():
                pass
        homes = self.links.homes()
        if len(homes) == 1:
            return PaperAt(homes[0], reference)
        every = self._every_paper()
        match every:
            case Failed():
                return every
            case (papers, silent):
                pass
        named = [paper.known.at for paper in papers if paper.known.at.paper == reference]
        if len(named) == 1 and not silent:
            return named[0]
        return _choose(
            "Several homes are connected, so give the address of the paper instead of its id.", named, silent
        )

    def _paper_of(self, where: Checkout | NoCheckout) -> PaperAt | Failed:
        """The paper of a checkout's repository."""
        every = self._every_paper()
        match every:
            case Failed():
                return every
            case (papers, silent):
                pass
        known = [paper.known.at for paper in papers]
        meant = self._meant(papers, where)
        match meant:
            case NoCheckout():
                why = self.wording.no_repository
            case NoPaper():
                why = self.wording.no_paper
            case SeveralPapers(several):
                why = "Several papers belong to this repository, so name the `paper`."
                known = [paper.at for paper in several]
            case OnePaper(paper):
                if not silent:
                    return paper.at
                why = "A home did not answer, and it may have a paper of this repository too, so name the `paper`."
        return _choose(why, known, silent)

    def _list_pins(self, at: PaperAt, document: str | None, after: int) -> Outcome:
        """list_pins."""
        answer = self._ask(at.home, "GET", _path(at, "/api/pins"))
        match answer:
            case Failed():
                return answer
            case Answer(status, body) if status == 200:
                page = pins_answer(body, document, after)
            case Answer():
                return Failed(_refusal(answer, at.url()))
        match page:
            case NotPins():
                return Failed("%s did not answer as a paper of a Limn home." % at.url())
            case PinPage(rows, total, following):
                shown: dict[str, object] = {"open_pins": total, "pins": list(rows)}
                if following is not None:
                    shown["next"] = following
                return _about(at, shown)

    def _read_pin(self, at: PaperAt, pin: int) -> Outcome:
        """read_pin."""
        answer = self._ask(at.home, "GET", _path(at, "/api/pins/%d" % pin))
        match answer:
            case Failed():
                return answer
            case Answer(status, body) if status == 200:
                shown = pin_answer(body)
            case Answer():
                return Failed(_refusal(answer, at.url()))
        match shown:
            case NotPins():
                return Failed("%s did not answer as a paper of a Limn home." % at.url())
            case dict():
                return _about(at, {"pin": shown})

    def _change(
        self, at: PaperAt, pin: int, action: str, body: Mapping[str, object], closing: str | None = None
    ) -> Outcome:
        """One claim, reply or close. `closing` is the reply of a close."""
        patience = 60.0 if closing is None else _CLOSE_PATIENCE
        answer = self._ask(at.home, "POST", _path(at, "/api/pins/%d/%s" % (pin, action)), body, patience)
        match answer:
            case Failed():
                return answer
            case Answer(status, raw) if status == 200:
                changed = change_answer(raw, closing)
            case Answer(status, raw):
                text = _refusal(answer, at.url())
                now = refused_pin(raw)
                return Failed(text if now is None else "%s\n%s\n%s" % (text, MATERIAL, _written({"pin": now})))
        match changed:
            case NotPins():
                return Failed(
                    "%s gave an answer that cannot be read. Read the pin again to see whether the change was made."
                    % at.url()
                )
            case NoSuchPin():
                return Failed("The paper %s has no pin %d. Nothing was changed." % (at.url(), pin))
            case Changed(row, True):
                text = "Pin %d was closed before this call, by another reply. Nothing was changed." % pin
                return Failed("%s\n%s\n%s" % (text, MATERIAL, _written({"pin": row})))
            case Changed(row, _):
                return _about(at, {"done": action, "pin": row})


def _path(at: PaperAt, rest: str) -> str:
    """The request path of something below a paper."""
    return "/p/%s%s" % (at.paper, rest)


def _about(at: PaperAt, shown: Mapping[str, object]) -> Said:
    """An answer with pin text in it: which paper it is, what the text is, and the data."""
    return Said("Paper: %s\n%s\n%s" % (at.url(), MATERIAL, _written(shown)))


def _written(shown: Mapping[str, object]) -> str:
    """The data as JSON, in the letters it was written with."""
    return json.dumps(shown, ensure_ascii=False)


def _choose(why: str, papers: Sequence[PaperAt], silent: Sequence[Failed]) -> Failed:
    """The question which paper is meant, with the addresses to choose from."""
    choice = ["- %s" % at.url() for at in papers[:50]]
    return Failed("\n".join([why, *(one.text for one in silent), *(["Papers:", *choice] if choice else [])]))


_MEANING = {
    "claimed": "Another agent holds this pin. Skip it.",
    "done": "This pin is already closed. Skip it.",
    "conflict": "The pin has changed since you read it, and nothing was written. Read it again and decide anew.",
    "full": "The conversation of this pin takes no more entries.",
    "pin_not_found": "The paper has no pin with this number.",
    "no_such_paper": "There is no such paper at this address; list_papers gives the papers.",
    "not_found": "There is nothing at this address; list_papers gives the papers.",
    "viewer_only": "The person this computer is connected for may only view here.",
}


def _refusal(answer: Answer, url: str) -> str:
    """What a refusal of the server means for the agent."""
    refusal = refusal_answer(answer.body)
    if refusal is None:
        if answer.status == 503:
            return "%s cannot be shown right now. Try again in a minute." % url
        return "%s answered with an error (HTTP %d)." % (url, answer.status)
    meaning = _MEANING.get(refusal.code or refusal.sentence, "The server refused (HTTP %d)." % answer.status)
    return meaning if refusal.sentence in ("", refusal.code) else "%s The server said: %s" % (meaning, refusal.sentence)
