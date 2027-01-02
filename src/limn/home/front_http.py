"""One connection to a home (docs/handbook/home.md, §요청 하나가 지나는 길): who asks is settled here, then one of the
home's own routes answers, or the paper's server does."""

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import ClassVar, TypeAlias
from urllib.parse import urlparse

from limn.home.agents_service import TOO_FAST
from limn.home.contracts import CannotDo, Listening, NoPaper, Reach, Starting, Stopped
from limn.home.forward_service import TO_PAPER, AnswerLost, Forwarded, NotAnswering, forward
from limn.home.page_answer import ALLOW_PAGE
from limn.home.papers_answer import STOPPED
from limn.home.peer_service import part_with, still_stands
from limn.home.refusal_answer import AGAIN, refusal_of, refusal_page
from limn.home.target_parse import HomePath, Nowhere, PaperPath, PaperWithoutSlash, target_of
from limn.home.values import PaperId, ReasonCode, Words
from limn.platform.effects import reading
from limn.platform.server_call import Answer as Answered
from limn.runtime.activity import RequestActivity
from limn.security.readers_service import Sight
from limn.security.values import NO_SUCH_PAPER, AuthProvider
from limn.web import request_input
from limn.web.answers import accepted
from limn.web.app import Actor, Json, Principal
from limn.web.csp import page_policy
from limn.web.errors import HTTPError, InputRejected, page_lang
from limn.web.guarded import Front, GuardedHandler, Server
from limn.web.parse import parse_flag
from limn.web.reply import Reply, json_reply

KNOWN_PEER = "127.0.0.1"  # how the identity check names a connection whose headers it may believe
NO_PATH = "없는 경로입니다: %s"
LEAVE = 2.0  # seconds a client who was turned away has to take its answer
NO_TOKEN = "에이전트의 토큰이 없습니다. 브라우저에서 허용을 받아야 합니다."
PAPERS = "/api/papers/"
CODE_MOST = 8192  # bytes of a request of whom nobody has been asked yet
MCP = "/mcp"
JSON_HEADERS = ("Host", "Authorization")  # of an agent's message, what its question to a paper needs


@dataclass(frozen=True)
class Unsigned:
    """A request that is answered without asking who sends it. body reads it as JSON; caller is whom it counts for."""

    raw: bytes
    body: Callable[[], Json]
    caller: str
    host: str


@dataclass(frozen=True)
class HomeRequest:
    """One request to the home itself. sight is what whoever asks may see of the papers; id is the part of the path a
    route leaves open, body empty for a GET."""

    principal: Principal
    sight: Sight
    query: Mapping[str, list[str]]
    body: Json
    id: str
    host: str


Answer: TypeAlias = Callable[[HomeRequest], "Reply | CannotDo"]
May: TypeAlias = Callable[[Principal], None]
UnsignedAnswer: TypeAlias = Callable[[Unsigned], "Reply | CannotDo"]
# A question to the home from inside it: method, path, body, and how long its answer may take.
Inside: TypeAlias = Callable[[str, str, bytes, float], Answered]


@dataclass(frozen=True)
class HomeRoute:
    """One of the home's own routes. before and after are the path around the id, after None for a path without one. may
    raises for who may not ask; uses says whether a request counts as somebody using the server."""

    method: str
    before: str
    after: str | None
    may: May
    answer: Answer
    uses: bool = True

    @property
    def names_paper(self) -> bool:
        """Whether the id in the path is a paper's."""
        return self.before == PAPERS and self.after is not None

    def id_in(self, method: str, path: str) -> str | None:
        """The id in a path this route answers ("" without one), None for any other path."""
        if method != self.method:
            return None
        if self.after is None:
            return "" if path == self.before else None
        held = path[len(self.before) : len(path) - len(self.after)]
        whole = path == self.before + held + self.after
        return held if whole and held and held.replace("-", "").isalnum() else None


def anyone(_principal: Principal) -> None:
    """Everybody who was let in, agents too."""


def people(principal: Principal) -> None:
    """People, whatever they may do."""
    if not principal.is_human():
        raise HTTPError(403, "에이전트 토큰으로는 할 수 없는 일입니다.", reason="not_allowed")


def owners(principal: Principal) -> None:
    """The owners of the home."""
    people(principal)
    if principal.role != "owner":
        raise HTTPError(403, "이 서버의 소유자만 할 수 있는 일입니다.", reason="owner_only")


def editors(principal: Principal) -> None:
    """People who may change papers."""
    people(principal)
    if principal.role not in ("editor", "owner"):
        raise HTTPError(403, "보기만 할 수 있는 계정이라 바꿀 수 없습니다.", reason="viewer_only")


@dataclass(frozen=True)
class PaperQuestion:
    """A question of an agent's message: as a request would ask it, and how long its answer may take."""

    method: str
    path: str
    body: bytes
    patience: float


@dataclass(frozen=True)
class HomeWeb:
    """What answers at a home's doors. door gives the checks for one paper's requests, or for the home's own; sight says
    what whoever asks may see of the papers; opener judges
    who opened the connection to a port, given whether it still stands, and peer whose word one request of it is; stranger
    names whom a connection without that trust counts for, and seat holds one of the few each of them has; caller names who
    asks without an identity; home_headers states a person to a paper's
    server; files answers the page's own files; unsigned are the paths that are answered before anybody is asked who they
    are; mcp answers a message of an agent's program, given the request's Host, its body and its headers, and challenge
    says to one without a good token where to get it; papers is the list for who asks; address_of gives a paper's address, None while the home's is not
    known."""

    door: Callable[[PaperId | None], Front]
    sight: Callable[[Principal], Sight]
    opener: Callable[[tuple[str, int], int, Callable[[], bool]], str]
    peer: Callable[[str, Message], str]
    stranger: Callable[[str], str | None]
    seat: Callable[[str], AbstractContextManager[bool]]
    caller: Callable[[str, Message], str]
    home_headers: Callable[[Actor], dict[str, str]]
    provider: AuthProvider
    reach: Callable[[PaperId], Reach]
    files: Callable[[str], Reply | None]
    routes: Sequence[HomeRoute]
    unsigned: Mapping[tuple[str, str], UnsignedAnswer]
    mcp: Callable[[str, bytes, Callable[[str], str | None], Inside], tuple[int, object | None]]
    challenge: Callable[[str], str]
    papers: Callable[[HomeRequest], Reply]
    version: Json
    activity: RequestActivity
    address_of: Callable[[PaperId], str | None]


class HomeHandler(GuardedHandler):
    """A connection to the home. `only` is set for the old port of a paper that came from an instance of its own: then
    every request is that paper's."""

    web: ClassVar[HomeWeb]
    only: ClassVar[PaperId | None] = None
    close_connection: bool
    _answered: bool
    _unread: bool
    _believed: bool = False  # whether this connection was opened by who may state identities
    _turned_away: bool = False  # whether its last request was refused before its body was read
    _also: tuple[str, str] | None = None  # one more header of the answer being sent (reset once sent)

    def _front(self) -> Front:
        """The checks, which accept a token of one paper for that paper's requests alone."""
        match target_of(self.path, self.only):
            case PaperPath(paper=paper) | PaperWithoutSlash(paper=paper):
                return self.web.door(paper)
            case HomePath() | Nowhere():
                return self.web.door(self.only)

    def handle(self) -> None:
        """Serve the connection. One that may not state identities needs a seat, of which each account or address has a
        few: whoever is nobody here could otherwise hold every connection of the home."""
        stranger = self.web.stranger(self._opener())
        if stranger is None:
            super().handle()
            return
        with self.web.seat(stranger) as seated:
            if seated:
                super().handle()

    def _opener(self) -> str:
        """Who opened the connection, asked of the kernel until it has been answered well."""
        if self._believed:
            return KNOWN_PEER
        match self.server:
            case Server(server_port=port):
                client = (self.client_address[0], self.client_address[1])
                opener = self.web.opener(client, port, lambda: still_stands(self.connection))
            case object():
                opener = self.client_address[0]
        self._believed = opener == KNOWN_PEER
        return opener

    def _peer(self) -> str:
        """Whose word this request is."""
        return self.web.peer(self._opener(), self.headers)

    def _guard(self) -> Principal | None:
        """Admit who asks. Who may not come in is told so before the body is read, and the connection ends: a body that
        comes slowly would hold it. So is who names a paper that is not there, as with one they may not see."""
        if any(self.headers.get(name) is not None for name in ("Content-Length", "Transfer-Encoding")):
            self._unread = self._turned_away = True
            try:
                self._check_origin()
                guards = self._front().guards
                principal = guards.identify(self.headers, self._peer())
                guards.admit(principal, self.headers.get("Host"), self.headers)
                match target_of(self.path, self.only):
                    case PaperPath(paper=paper) | PaperWithoutSlash(paper=paper):
                        self._there(paper)
                    case HomePath() | Nowhere():
                        pass
            except HTTPError:
                self.close_connection = True
                raise
            self._turned_away = False
        return super()._guard()

    def _discard_body(self) -> None:
        """Take what a client still sends of a refused body; from one that was turned away, for a moment only."""
        if not self._turned_away:
            super()._discard_body()
            return
        part_with(self.connection, LEAVE)

    def _wants_page(self) -> bool:
        """Whether a browser opens the list or a paper, and so reads a page better than JSON."""
        if self.command != "GET" or "text/html" not in (self.headers.get("Accept") or ""):
            return False
        match target_of(self.path, self.only):
            case HomePath(path="/") | PaperPath(path="/") | PaperWithoutSlash():
                return True
            case HomePath(path=path):
                return path == ALLOW_PAGE
            case object():
                return False

    def _refuse(self, e: HTTPError) -> None:
        """Send a refusal, to a browser that opens a page as one with the way back to the list."""
        self._also = ("Retry-After", str(AGAIN)) if e.code == 503 else ("Allow", "POST") if e.code == 405 else None
        if not self._wants_page():
            self._json(e.body, e.code)
            return
        match request_input.query_values(urlparse(self.path).query):
            case InputRejected():
                asked: dict[str, list[str]] = {}
            case dict() as asked:
                pass
        front = self._front()
        page = refusal_page(e, page_lang(self.headers, asked, front.settings().ui_lang), front.messages())
        kind = "text/html; charset=utf-8"
        self._send(e.code, page.encode(), kind, csp=page_policy(page), reason=e.reason)

    def end_headers(self) -> None:
        """The headers of every answer, and what a refusal adds."""
        if self._also is not None:
            self.send_header(*self._also)
            self._also = None
        super().end_headers()

    def _challenge(self) -> str:
        """The WWW-Authenticate of a 401: at the MCP address, where an agent's program asks the person to let it in."""
        match target_of(self.path, self.only):
            case HomePath(path=path) if path == MCP:
                return self.web.challenge(self.headers.get("Host") or "")
            case object():
                return super()._challenge()

    def do_GET(self) -> None:
        """Answer without changing anything."""
        with reading():
            self._run(self._answer)

    def do_POST(self) -> None:
        """Answer a request that may change something."""
        self._run(self._answer)

    def _answer(self, work: ExitStack) -> None:
        """Settle who asks, and have the request answered."""
        target = target_of(self.path, self.only)
        match target:
            case HomePath(path=path) if (answer := self.web.unsigned.get((self.command, path))) is not None:
                self._unsigned(work, answer)
                return
            case HomePath(path=path) if path == MCP:
                self._mcp(work)
                return
            case object():
                pass
        principal = self._guard()
        if principal is None:
            self.close_connection = True
            self._send(*json_reply(self.web.version))
            return
        match target:
            case HomePath(path=path, query=query):
                self._own(work, principal, path, query)
            case PaperPath() as paper:
                moved = self._moved(paper)
                if moved is not None:
                    self._redirect(302, moved)
                elif self.only is not None and paper.path == "/sw.js":
                    self._own(work, principal, paper.path, "")  # ends the worker the instance left in the browser
                else:
                    self._paper(work, principal, paper)
            case PaperWithoutSlash(paper=paper):
                self._there(paper)
                self._redirect(308, "/p/%s/" % paper)
            case Nowhere():
                raise HTTPError(404, NO_PATH % self.path[:100], reason="not_found")

    def _moved(self, asked: PaperPath) -> str | None:
        """Where a browser is sent that opened the paper at the address it had before."""
        old = self.only is not None and asked.path == "/" and self._wants_page()
        return self.web.address_of(asked.paper) if old else None

    def _redirect(self, code: int, url: str) -> None:
        """Send the client on."""
        self.send_response(code)
        self.send_header("Location", url)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _unsigned(self, work: ExitStack, answer: UnsignedAnswer) -> None:
        """Answer without asking who it is: what is sent is all that counts. Each address has a few such requests at
        once, and small ones."""
        self._unread = self._turned_away = self.close_connection = True
        self._check_origin()
        size = self.headers.get("Content-Length") or ""
        if len(size) > 4 or (size.isascii() and size.isdigit() and int(size) > CODE_MOST):
            raise HTTPError(413, "요청 본문이 너무 큽니다.", reason="body_too_large")
        caller = self.web.caller(self._opener(), self.headers)
        if not work.enter_context(self.web.seat("code:" + caller)):
            raise refusal_of(TOO_FAST)
        self._read_raw()
        work.enter_context(self.web.activity.request(renew=False))
        self._reply(answer(Unsigned(self._raw, self._body, caller, self.headers.get("Host") or "")))

    def _mcp(self, work: ExitStack) -> None:
        """Answer a message of an agent's program. Only a token counts here. A person's own computer sends their name with
        every request, so a page of another site that reaches this address would otherwise act as them."""
        if self.command != "POST":
            raise HTTPError(405, "이 주소는 POST 만 받습니다.", reason="method_not_allowed")
        if self.headers.get("Authorization") is None:
            self._unread = self._turned_away = self.close_connection = True
            self._check_origin()
            raise HTTPError(401, NO_TOKEN, reason="unauthenticated")
        principal = self._guard()
        if principal is None or principal.via != "token":
            raise HTTPError(401, NO_TOKEN, reason="unauthenticated")
        work.enter_context(self.web.activity.request(renew=False, login=principal.update_login()))

        def inside(method: str, path: str, body: bytes, patience: float) -> Answered:
            """One question of the message to this home."""
            try:
                return self._inside(work, principal, PaperQuestion(method, path, body, patience))
            except HTTPError as refused:
                return Answered(refused.code, json_reply(refused.body).body)

        status, message = self.web.mcp(self.headers.get("Host") or "", self._raw, self.headers.get, inside)
        self._send(*(Reply(status, b"", "text/plain") if message is None else json_reply(message, status)))

    def _inside(self, work: ExitStack, principal: Principal, asked: PaperQuestion) -> Answered:
        """Answer a question of an agent's message as if it had come by itself: the list, or a paper's server, which
        judges the token again."""
        match target_of(asked.path):
            case HomePath(path="/api/papers") if asked.method == "GET":
                host = self.headers.get("Host") or ""
                reply = self.web.papers(HomeRequest(principal, self.web.sight(principal), {}, {}, "", host))
                return Answered(reply.code, reply.body)
            case PaperPath(paper=paper) as target:
                guards = self.web.door(paper).guards
                guards.admit(guards.identify(self.headers, self._peer()), self.headers.get("Host"), self.headers)
            case HomePath() | PaperWithoutSlash() | Nowhere():
                raise HTTPError(404, NO_PATH % asked.path[:100], reason="not_found")
        work.enter_context(self.web.activity.request(renew=asked.method == "POST", login=principal.update_login()))
        stated = [(name, value) for name in JSON_HEADERS if (value := self.headers.get(name)) is not None]
        stated.append(("Content-Type", "application/json"))
        socket = self._socket(paper, principal)
        with forward(socket, asked.method, target.target, stated, asked.body, asked.patience) as answer:
            match answer:
                case NotAnswering():
                    raise self._not_now()
                case Forwarded():
                    return Answered(answer.status, b"".join(answer.pieces()))

    def _reply(self, answer: Reply | CannotDo) -> None:
        """Send what a route answered."""
        match answer:
            case CannotDo() as why:
                raise refusal_of(why)
            case Reply():
                self._send(*answer)

    def _there(self, paper: str, sight: Sight | None = None) -> None:
        """404 for a paper that is not on the list, and in the same words for one that is not in sight."""
        if (sight is not None and not sight.sees(paper)) or type(self.web.reach(PaperId(paper))) is NoPaper:
            raise HTTPError(404, NO_SUCH_PAPER, reason="no_such_paper")

    def _own(self, work: ExitStack, principal: Principal, path: str, query: str) -> None:
        """Answer one of the home's own paths."""
        found = self.web.files(path) if self.command == "GET" else None
        if found is not None:
            work.enter_context(self.web.activity.request(renew=path == "/", login=principal.update_login()))
            self._send(*found)
            return
        for route in self.web.routes:
            held = route.id_in(self.command, path)
            if held is None:
                continue
            route.may(principal)
            sight = self.web.sight(principal)
            if route.names_paper:
                self._there(held, sight)
            work.enter_context(self.web.activity.request(renew=route.uses, login=principal.update_login()))
            body = self._body() if self.command == "POST" else {}
            asked = accepted(request_input.query_values(query))
            self._reply(route.answer(HomeRequest(principal, sight, asked, body, held, self.headers.get("Host") or "")))
            return
        raise HTTPError(404, NO_PATH % path[:100], reason="not_found")

    def _stated(self, principal: Principal) -> list[tuple[str, str]]:
        """The headers for the paper's server: those of the request it reads, and who asks as the home knows it. A token
        is judged there by the same file, and nothing else the request says of an identity goes along."""
        kept = [(name, value) for name in TO_PAPER if (value := self.headers.get(name)) is not None]
        if principal.via == "token":
            return kept
        said = [(name, value) for name, value in kept if name != "Authorization"]
        return said + list(self.web.home_headers(principal.actor).items())

    def _count(self, work: ExitStack, principal: Principal, asked: PaperPath) -> None:
        """Count the request as a paper's own server does: one that only looks for news is nobody at work."""
        posted, path = self.command == "POST", asked.path
        metadata = path == "/api/meta"
        if path in ("/api/version", "/api/update/status"):
            return
        if metadata and parse_flag(accepted(request_input.query_values(asked.query)), "light"):
            return
        login = principal.update_login()
        work.enter_context(self.web.activity.request(renew=posted or metadata, login=login))

    def _socket(self, paper: PaperId, principal: Principal) -> Path:
        """Where the paper's server listens, or the refusal while it does not."""
        match self.web.reach(paper):
            case NoPaper():
                raise HTTPError(404, NO_SUCH_PAPER, reason="no_such_paper")
            case Starting():
                raise self._not_now()
            case Stopped(words=words, reason=reason):
                said = words if principal.role == "owner" else Words("")
                raise HTTPError(503, said or STOPPED, reason=reason)
            case Listening(socket=socket):
                return socket

    def _paper(self, work: ExitStack, principal: Principal, asked: PaperPath) -> None:
        """Hand the request to the paper's server."""
        socket = self._socket(asked.paper, principal)
        self._count(work, principal, asked)
        try:
            with forward(socket, self.command, asked.target, self._stated(principal), self._raw) as answer:
                match answer:
                    case NotAnswering():
                        raise self._not_now()
                    case Forwarded():
                        self._relay(answer)
        except AnswerLost:
            if self.command == "GET" and not self._answered:
                raise self._not_now() from None
            self.close_connection = True  # whether it was done is not known, and a made-up answer would say it is

    @staticmethod
    def _not_now() -> HTTPError:
        """The paper's server takes no requests at this moment."""
        return refusal_of(CannotDo(ReasonCode("starting"), Words("논문을 준비하고 있습니다. 잠시 뒤 다시 여세요.")))

    def _relay(self, answer: Forwarded) -> None:
        """Send the paper server's answer on as it is: it has set every header of its own, this page's policy too."""
        if answer.status >= 400:
            self.close_connection = True
        self.send_response_only(answer.status)
        self.send_header("Date", self.date_time_string())
        for name, value in answer.headers:
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self._pace.begin(answer.size)
        self._answered = True
        super(GuardedHandler, self).end_headers()
        for piece in answer.pieces():
            with self._pace.step():
                self.wfile.write(piece)
