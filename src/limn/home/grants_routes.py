"""How a person lets an agent's program in with one press, over HTTP (docs/handbook/home.md, §에이전트 연결).

The home is its own authorization server. What a program asks before anybody is known of it stands in `unsigned`; the
person's answer is a route like any other, for people who may have agents."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from limn.home.agents_service import Agents
from limn.home.contracts import CannotDo
from limn.home.front_http import MCP, HomeRequest, HomeRoute, Unsigned, UnsignedAnswer, editors
from limn.home.grants_parse import (
    CODE_GRANT,
    Ask,
    Client,
    Exchange,
    NotTaken,
    Place,
    Program,
    ThisComputer,
    Website,
    asked_in,
    exchange_in,
    registration,
)
from limn.home.grants_service import Granted, Grants
from limn.home.page_answer import ALLOW_PAGE
from limn.home.setup_answer import PATH as SETUP, setup_answer
from limn.home.values import Login, ReasonCode, Words
from limn.platform.text import is_text
from limn.web.reply import Reply, json_reply

SCOPE = "pins"
RESOURCE_META = "/.well-known/oauth-protected-resource"
SERVER_META = "/.well-known/oauth-authorization-server"
OPENID_META = "/.well-known/openid-configuration"  # where a program looks that does not find the other one
REGISTER, TOKEN = "/oauth/register", "/oauth/token"
ASKED, ALLOW = "/api/agents/asked", "/api/agents/allow"

Body = Mapping[str, object]


def challenge(address: str) -> str:
    """The WWW-Authenticate of a request to the MCP address without a token that is good: where to ask for one."""
    return 'Bearer resource_metadata="%s%s%s", scope="%s"' % (address, RESOURCE_META, MCP, SCOPE)


@dataclass(frozen=True)
class GrantAnswers:
    """One method for each path. address is the home's address as the request's Host makes it known."""

    agents: Agents
    grants: Grants
    address: Callable[[str], str]

    def resource(self, asked: Unsigned) -> Reply:
        """What the MCP address is, and who lets programs in to it (RFC 9728)."""
        address = self.address(asked.host)
        return json_reply(
            {
                "resource": address + MCP,
                "authorization_servers": [address],
                "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"],
                "resource_name": "Limn",
            }
        )

    def server(self, asked: Unsigned) -> Reply:
        """Where a program registers, sends the person and fetches its token (RFC 8414)."""
        address = self.address(asked.host)
        return json_reply(
            {
                "issuer": address,
                "authorization_endpoint": address + ALLOW_PAGE,
                "token_endpoint": address + TOKEN,
                "registration_endpoint": address + REGISTER,
                "scopes_supported": [SCOPE],
                "response_types_supported": ["code"],
                "response_modes_supported": ["query"],
                "grant_types_supported": [CODE_GRANT],
                "token_endpoint_auth_methods_supported": ["none"],
                "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": True,
            }
        )

    @staticmethod
    def register(asked: Unsigned) -> Reply:
        """Give a program its client_id. Nothing is kept of it here."""
        match registration(asked.body()):
            case NotTaken() as why:
                return _refused(why)
            case Client(id=made, name=name, redirects=redirects):
                fields = {"client_id": made, "client_name": name, "redirect_uris": [one.uri for one in redirects]}
                fixed = {
                    "grant_types": [CODE_GRANT],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": "none",
                    "scope": SCOPE,
                }
                return json_reply({**fields, **fixed}, 201)

    def token(self, asked: Unsigned) -> Reply:
        """Change a code for a token. It is the token of an agent like any other, which the person ends on the page."""
        match exchange_in(asked.raw):
            case NotTaken() as why:
                return _refused(why)
            case Exchange() as brought:
                pass
        if not self._here(brought.resource, asked.host):
            return _refused(ELSEWHERE)
        match self.grants.take(brought):
            case NotTaken() as why:
                return _refused(why)
            case Granted(login=login, device=device):
                made = self.agents.give(login, device)
        if made is None:
            return _refused(NotTaken("invalid_grant", "the person may not connect agents any more"))
        return json_reply({"access_token": made.secret, "token_type": "Bearer", "scope": SCOPE})

    def setup(self, asked: Unsigned) -> Reply:
        """GET /setup."""
        return setup_answer(self.address(asked.host))

    def asked(self, asked: HomeRequest) -> Reply | CannotDo:
        """GET /api/agents/asked: what the page asks the person, from the query a program opened it with."""
        match self._ask(asked.query.get("request", [""])[0], asked.host):
            case CannotDo() as why:
                return why
            case Ask(client=client, redirect=redirect):
                return json_reply(
                    {"program": client.name, "returns_to": {**_place(redirect.place), "address": redirect.uri}}
                )

    def allow(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/agents/allow: the person's answer, and where the browser takes it. The question is read anew from
        the very query the page showed it from."""
        request, allowed = asked.body.get("request"), asked.body.get("allow")
        match self._ask(request if is_text(request) else "", asked.host):
            case CannotDo() as why:
                return why
            case Ask() as ask:
                pass
        login = Login(asked.principal.actor["login"])
        fields = {"code": self.grants.give(login, ask)} if allowed is True else {"error": "access_denied"}
        if ask.state is not None:
            fields["state"] = ask.state
        return json_reply({"go": ask.redirect.with_answer({**fields, "iss": self.address(asked.host)})})

    def _ask(self, request: str, host: str) -> Ask | CannotDo:
        """The question, or what is wrong with it."""
        match asked_in(request):
            case Ask() as ask if self._here(ask.resource, host):
                return ask
            case Ask():
                return _cannot(ELSEWHERE)
            case NotTaken() as why:
                return _cannot(why)

    def _here(self, resource: str | None, host: str) -> bool:
        """Whether what a program wants a token for is this home. Named when the person is asked, it may be left out when
        the code is changed."""
        address = self.address(host)
        return resource is None or resource.rstrip("/") in (address, address + MCP)


ELSEWHERE = NotTaken("invalid_target", "resource is not this server")


def _refused(why: NotTaken) -> Reply:
    """An error as a program reads it (RFC 6749, 5.2)."""
    return json_reply({"error": why.error, "error_description": why.why}, 400)


def _cannot(why: NotTaken) -> CannotDo:
    """An error as the page shows it."""
    return CannotDo(ReasonCode("bad_request"), Words("에이전트 프로그램의 요청이 올바르지 않습니다: %s" % why.why))


def _place(place: Place) -> Mapping[str, str]:
    """Where the browser goes after the answer, for the page to say."""
    match place:
        case ThisComputer():
            return {"kind": "computer", "name": ""}
        case Website(host=host):
            return {"kind": "site", "name": host}
        case Program(scheme=scheme):
            return {"kind": "program", "name": scheme}


def grant_routes(answers: GrantAnswers) -> tuple[HomeRoute, ...]:
    """The person's part."""
    return (
        HomeRoute("GET", ASKED, None, editors, answers.asked),
        HomeRoute("POST", ALLOW, None, editors, answers.allow),
    )


def unsigned_paths(answers: GrantAnswers) -> Mapping[tuple[str, str], UnsignedAnswer]:
    """The program's part: what is answered before anybody is asked who they are. None of it tells of a paper or a
    person, and only a code that a person's press made gives anything."""
    return {
        ("GET", RESOURCE_META): answers.resource,
        ("GET", RESOURCE_META + MCP): answers.resource,
        ("GET", SERVER_META): answers.server,
        ("GET", OPENID_META): answers.server,
        ("POST", REGISTER): answers.register,
        ("POST", TOKEN): answers.token,
        ("GET", SETUP): answers.setup,
    }
