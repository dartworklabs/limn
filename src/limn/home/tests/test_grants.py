"""An agent's program that a person lets in with one press: what it may ask, what the press gives it, and nothing more."""

import base64
import hashlib
import json
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from hypothesis import given, strategies as st

from limn.home.grants_parse import Ask, Client, NotTaken, asked_in, client_in, redirect_in, registration
from limn.home.grants_service import AT_ONCE, GOOD_FOR, NOT_GOOD, Granted, Grants
from limn.home.values import Login

from helpers_papers_home import ALICE, BOB, CAROL, DAVE, Answer, Bench, bench, headers_of, until

HOME = "https://limn.example.ts.net"
LOOPBACK = "http://127.0.0.1:41234/callback"
VERIFIER = "v" * 60
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Bench]:
    """A home."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run)) as made:
        yield made


def client(name: str = "Claude Code", *uris: str) -> Client:
    """A program that registered."""
    made = registration({"client_name": name, "redirect_uris": list(uris or (LOOPBACK,))})
    assert isinstance(made, Client), made
    return made


def query(of: Client, **instead: str | None) -> str:
    """The query a program opens the browser with. A field given as None is left out."""
    fields = {
        "response_type": "code",
        "client_id": of.id,
        "redirect_uri": LOOPBACK,
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "s/1+2",
        "scope": "pins",
        "resource": HOME + "/mcp",
        **instead,
    }
    return urlencode({name: value for name, value in fields.items() if value is not None})


def allow(home: Bench, of: Client, login: str = BOB, **instead: str | None) -> dict[str, str]:
    """What the program gets back after the person pressed [허용]."""
    answer = home.post("/api/agents/allow", {"request": query(of, **instead), "allow": True}, login=login)
    assert answer.status == 200, answer.body
    return {name: values[0] for name, values in parse_qs(urlsplit(answer.json["go"]).query).items()}


def exchange(home: Bench, of: Client, code: str, **instead: str | None) -> Answer:
    """Change the code for a token, as a program does: nobody's name on the request."""
    fields = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": of.id,
        "redirect_uri": LOOPBACK,
        "code_verifier": VERIFIER,
        "resource": HOME + "/mcp",
        **instead,
    }
    body = urlencode({name: value for name, value in fields.items() if value is not None}).encode()
    return home.post("/oauth/token", body, login=None, headers=FORM)


def token(home: Bench, login: str = BOB, name: str = "Claude Code") -> str:
    """The token of a program this person let in."""
    of = client(name)
    answer = exchange(home, of, allow(home, of, login)["code"])
    assert answer.status == 200, answer.body
    return answer.json["access_token"]


def message(home: Bench, method: str, bearer: str | None, login: str | None = None, **params: object) -> Answer:
    """One message to the MCP address."""
    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method}
    if "name" in params:
        headers["Mcp-Name"] = str(params["name"])
    if bearer is not None:
        headers["Authorization"] = "Bearer " + bearer
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": META}}
    return home.post("/mcp", body, login=login, headers=headers)


def tool(home: Bench, bearer: str, name: str, **arguments: object) -> tuple[bool, str]:
    """Call a tool: whether it did what it was asked, and its text."""
    answer = message(home, "tools/call", bearer, name=name, arguments=arguments)
    assert answer.status == 200, answer.body
    said = answer.json["result"]
    return not said["isError"], said["content"][0]["text"]


# ---------------------------------------------------------------- the whole way


def test_a_program_finds_the_way_in_from_the_address_alone(home: Bench) -> None:
    """Each step is named by the one before, and the last gives a token that reads the papers."""
    paper = home.add("heat")
    shut = message(home, "tools/list", None)
    assert shut.status == 401
    told = shut.headers["WWW-Authenticate"]
    assert 'scope="pins"' in told
    at = told.split('resource_metadata="')[1].split('"')[0]
    resource = home.get(at.removeprefix(HOME), login=None).json
    assert resource["resource"] == HOME + "/mcp"
    (issuer,) = resource["authorization_servers"]
    server = home.get("/.well-known/oauth-authorization-server", login=None).json
    assert (server["issuer"], server["code_challenge_methods_supported"]) == (issuer, ["S256"])
    made = home.post(
        server["registration_endpoint"].removeprefix(HOME),
        {
            "client_name": "Paper Desk",
            "redirect_uris": ["https://code.example.com/callback"],
            "application_type": "web",
        },
        login=None,
    )
    assert made.status == 201
    fields = {"client_id": made.json["client_id"], "redirect_uri": "https://code.example.com/callback"}
    request = query(client(), **fields)
    page = home.get(server["authorization_endpoint"].removeprefix(HOME) + "?" + request, BOB)
    assert (page.status, "form-action 'none'" in page.headers["Content-Security-Policy"]) == (200, True)
    asked = home.get("/api/agents/asked?" + urlencode({"request": request}), BOB).json
    place = {"kind": "site", "name": "code.example.com", "address": "https://code.example.com/callback"}
    assert asked == {"program": "Paper Desk", "returns_to": place}
    go = home.post("/api/agents/allow", {"request": request, "allow": True}, login=BOB).json["go"]
    assert go.startswith("https://code.example.com/callback?")
    back = {name: values[0] for name, values in parse_qs(urlsplit(go).query).items()}
    assert (back["state"], back["iss"]) == ("s/1+2", HOME)
    given = exchange(home, client(), back["code"], **fields)
    assert given.headers["Cache-Control"] == "no-store"
    bearer = given.json["access_token"]
    ok, text = tool(home, bearer, "list_papers")
    assert ok
    assert "%s/p/%s" % (HOME, paper) in text
    (agent,) = home.get("/api/agents", BOB).json["agents"]
    assert (agent["device"], agent["owner"]) == ("Paper Desk", BOB)
    home.post("/api/agents/%s/revoke" % agent["id"], login=BOB)
    assert message(home, "tools/list", bearer).status == 401


def test_a_pin_is_changed_by_the_paper_s_server_which_judges_the_token_itself(home: Bench) -> None:
    """The home adds nobody's name, and what else the message's request says does not go along."""
    paper = home.add("heat")
    bearer = token(home)
    headers = {"Authorization": "Bearer " + bearer, "X-Limn-Login": ALICE, "Accept-Encoding": "gzip"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    body["params"] = {"name": "reply_to_pin", "arguments": {"paper": paper, "pin": 3, "text": "Yes."}}
    assert home.post("/mcp", body, login=ALICE, headers=headers).status == 200
    assert home.asked(paper) == ["POST /api/pins/3/reply"]
    web = home.home.web
    seen: list[bytes] = []
    original = web.mcp

    def spy(host: str, raw: bytes, header: object, inside: object) -> tuple[int, object]:
        """Ask the paper's server directly and keep what it was sent."""
        seen.append(inside("POST", "/p/%s/api/pins/3/reply" % paper, b"{}", 5.0).body)
        return original(host, raw, header, inside)

    object.__setattr__(web, "mcp", spy)
    home.post("/mcp", body, login=ALICE, headers=headers)
    sent = headers_of(type("Echo", (), {"json": json.loads(seen[0])}))
    assert sent["Authorization"] == "Bearer " + bearer
    assert not [name for name in sent if name.lower().startswith(("x-limn", "tailscale", "x-forwarded", "accept"))]


# ---------------------------------------------------------------- who may what


def test_the_mcp_address_takes_a_token_and_no_person(home: Bench) -> None:
    """A person's computer sends their name with every request, those of a program they never let in too."""
    for login in (ALICE, BOB, None, DAVE):
        answer = message(home, "tools/list", None, login)
        assert (answer.status, "resource_metadata" in answer.headers["WWW-Authenticate"]) == (401, True)
    wrong = message(home, "tools/list", "limn_" + "x" * 43, ALICE)
    assert (wrong.status, "resource_metadata" in wrong.headers["WWW-Authenticate"]) == (401, True)
    got = home.get("/mcp", ALICE)
    assert (got.status, got.headers["Allow"]) == (405, "POST")
    bearer = token(home)
    other = home.post("/mcp", {}, login=None, headers={"Authorization": "Bearer " + bearer, "Origin": "https://x.test"})
    assert other.status == 403


def test_who_may_not_have_agents_cannot_let_one_in(home: Bench) -> None:
    """Nor can an agent let in another one, or a site that a person looks at."""
    request = query(client())
    body = {"request": request, "allow": True}
    for login in (CAROL, DAVE, None):
        assert home.post("/api/agents/allow", body, login=login).status in (401, 403)
        assert home.get("/api/agents/asked?" + urlencode({"request": request}), login).status in (401, 403)
    bearer = {"Authorization": "Bearer " + token(home)}
    assert home.post("/api/agents/allow", body, login=None, headers=bearer).status == 403
    for elsewhere in ({"Origin": "https://evil.example.com"}, {"Sec-Fetch-Site": "cross-site"}):
        assert home.post("/api/agents/allow", body, login=BOB, headers=elsewhere).status == 403
    page = home.get("/oauth/authorize?" + request, DAVE, headers={"Accept": "text/html"})
    assert (page.status, "text/html" in page.headers["Content-Type"]) == (403, True)


def test_an_agent_sees_what_its_person_sees(home: Bench) -> None:
    """A paper that is hidden from them is one that is not there."""
    paper = home.add("heat")
    bearer = token(home)
    assert tool(home, bearer, "read_pin", paper=paper, pin=3)[1].startswith("%s/p/%s did not answer as" % (HOME, paper))
    assert home.post("/api/papers/%s/readers" % paper, {"readers": {"people": [ALICE], "groups": []}}).status == 200
    before = home.asked(paper)
    ok, text = tool(home, bearer, "read_pin", paper=paper, pin=3)
    assert (ok, "no such paper" in text) == (False, True), text
    assert home.asked(paper) == before
    assert paper not in tool(home, bearer, "list_papers")[1]


def test_who_leaves_the_list_leaves_no_way_in(home: Bench) -> None:
    """Neither with the token nor with a code that waits."""
    of = client()
    code, bearer = allow(home, of)["code"], token(home)
    assert home.post("/api/people/remove", {"login": BOB}).status == 200
    assert message(home, "tools/list", bearer).status == 401
    until(lambda: exchange(home, of, code).status == 400)


def test_who_comes_back_finds_no_code_that_waited(home: Bench) -> None:
    """As with their tokens: whoever holds one has nothing of it."""
    of = client()
    code = allow(home, of)["code"]
    assert home.post("/api/people/remove", {"login": BOB}).status == 200
    home.home.agents.end_those_of_who_left()
    assert home.post("/api/people/add", {"login": BOB, "role": "editor"}).status == 200
    assert exchange(home, of, code).json["error"] == "invalid_grant"


def test_a_length_that_is_no_number_is_a_bad_request(home: Bench) -> None:
    """It is read before anybody is known."""
    answer = home.ask("POST", "/oauth/token", None, headers={"Content-Length": "\u00b2"})
    assert answer.status == 400


def test_a_refusal_goes_back_to_the_program(home: Bench) -> None:
    """It can then say so instead of waiting."""
    answer = home.post("/api/agents/allow", {"request": query(client()), "allow": "true"}, login=BOB).json["go"]
    back = parse_qs(urlsplit(answer).query)
    assert (back["error"], back["iss"], "code" in back) == (["access_denied"], [HOME], False)
    assert home.get("/api/agents", BOB).json["agents"] == []


# ---------------------------------------------------------------- codes


def test_a_code_is_for_one_program_one_time(home: Bench) -> None:
    """Whoever reads it on its way has nothing without what the program kept to itself, and ends it."""
    of, other = client(), client("Other")
    for instead in (
        {"code_verifier": "w" * 60},
        {"client_id": other.id},
        {"redirect_uri": "http://127.0.0.1:41235/callback"},
    ):
        code = allow(home, of)["code"]
        assert exchange(home, of, code, **instead).json["error"] == "invalid_grant"
        assert exchange(home, of, code).json["error"] == "invalid_grant"
    code = allow(home, of)["code"]
    assert exchange(home, of, code, resource="https://elsewhere.example.com/mcp").json["error"] == "invalid_target"
    assert exchange(home, of, code).status == 200
    assert exchange(home, of, code).json["error"] == "invalid_grant"
    assert len(home.get("/api/agents", BOB).json["agents"]) == 1


def test_a_code_is_over_after_some_minutes_and_few_wait() -> None:
    """The oldest gives way; another person's stay."""
    now = [0.0]
    grants = Grants(lambda: now[0])
    ask = asked_in(query(client()))
    assert isinstance(ask, Ask)

    def take(code: str) -> object:
        """Bring the code."""
        from limn.home.grants_parse import Exchange

        return grants.take(Exchange(code, ask.client.id, None, VERIFIER, None))

    theirs = grants.give(Login(ALICE), ask)
    first, *_, last = [grants.give(Login(BOB), ask) for _ in range(AT_ONCE + 1)]
    assert take(first) is NOT_GOOD
    now[0] = GOOD_FOR - 1
    assert take(last) == Granted(Login(BOB), "Claude Code")
    assert take(theirs) == Granted(Login(ALICE), "Claude Code")
    late = grants.give(Login(BOB), ask)
    assert late not in repr(grants)
    now[0] += GOOD_FOR
    assert take(late) is NOT_GOOD


# ---------------------------------------------------------------- what a program sends


@pytest.mark.parametrize(
    ("uri", "good"),
    [
        ("https://code.example.com/callback?x=1", True),
        ("http://localhost:3000/callback", True),
        ("http://[::1]:3000/callback", True),
        ("cursor://anysphere.cursor-mcp/oauth/callback", True),
        ("com.example.app:/oauth", True),
        ("http://code.example.com/callback", False),
        ("http://127.0.0.1.example.com/", False),
        ("http://127.0.0.1@example.com/", False),
        ("https://user@code.example.com/", False),
        ("https://code.example.com/#x", False),
        ("https://code.example.com\\@evil.example.com/", False),
        ("https:///callback", False),
        ("https://code.example.com:x/", False),
        ("https://code%2eexample.com/", False),
        ("https://code.example.com%E3%80%82evil.example.com/", False),
        ("microsoft-edge:https://evil.example.com/cb", False),
        ("anything:https://evil.example.com/cb", False),
        ("anything://x?u=https%3A//evil.example.com", False),
        ("googlechrome://evil.example.com/cb", False),
        ("ms-msdt:/id", False),
        ("search-ms:query=x", False),
        ("shell:startup", False),
        ("javascript:alert(1)", False),
        ("JavaScript://x/%0aalert(1)", False),
        ("data:text/html,x", False),
        ("intent://x#Intent;end", False),
        ("/callback", False),
        ("https://code.example.com/a b", False),
        ("https://code.example.com/\n", False),
        ("", False),
        (None, False),
    ],
)
def test_the_browser_is_sent_back_only_where_a_program_can_be(uri: object, good: bool) -> None:
    """A page of this origin follows the address, so what a browser would run is none."""
    assert (redirect_in(uri) is not None) == good


def test_only_the_port_of_this_computer_may_differ() -> None:
    """A program takes the port that is free; everything else is as it registered."""
    local, site = client("a", "http://127.0.0.1/callback"), client("b", "https://code.example.com/callback")
    for of, uri, good in (
        (local, "http://127.0.0.1:50000/callback", True),
        (local, "http://127.0.0.1:50000/other", False),
        (local, "http://localhost:50000/callback", False),
        (site, "https://code.example.com/callback", True),
        (site, "https://code.example.com:444/callback", False),
        (site, "https://code.example.com/callback/", False),
        (site, LOOPBACK, False),
        (site, None, True),
    ):
        assert isinstance(asked_in(query(of, redirect_uri=uri)), Ask) == good, uri


@pytest.mark.parametrize(
    "instead",
    [
        {"client_id": None},
        {"client_id": "somebody"},
        {"response_type": "token"},
        {"code_challenge": None},
        {"code_challenge": "short"},
        {"code_challenge_method": "plain"},
        {"code_challenge_method": None},
        {"state": "x" * 1001},
        {"resource": None},
    ],
)
def test_a_question_that_is_not_whole_is_not_asked(home: Bench, instead: Mapping[str, str | None]) -> None:
    """The page says so, and nothing is given."""
    request = query(client(), **instead)
    assert isinstance(asked_in(request), NotTaken)
    for answer in (
        home.get("/api/agents/asked?" + urlencode({"request": request}), BOB),
        home.post("/api/agents/allow", {"request": request, "allow": True}, login=BOB),
    ):
        assert (answer.status, answer.json["reason"]) == (400, "bad_request")


def test_a_question_for_another_server_is_not_asked(home: Bench) -> None:
    """A program that mixed up two servers would hand this token to the other."""
    request = query(client(), resource="https://elsewhere.example.com/mcp")
    assert home.post("/api/agents/allow", {"request": request, "allow": True}, login=BOB).status == 400
    for same in (HOME, HOME + "/", HOME + "/mcp"):
        assert allow(home, client(), resource=same)["code"]


def test_a_registration_is_read_back_as_it_was_given() -> None:
    """The name is one line of letters that are seen, and a client_id somebody changed is none."""
    made = client("  Claude\n\u202e Code ", LOOPBACK, "https://a.example.com/cb")
    assert made.name == "Claude Code"
    assert client_in(made.id) == made
    assert client("x" * 99).name == "x" * 40
    for unseen in (" ", "\u3164\u2800", "\u115f\u1160\uffa0"):
        assert client(unseen).name == "agent"
    assert client("e" + "\u0301" * 30 + "x").name == "e\u0301\u0301x"
    assert client_in(made.id + "=") is None
    for bad in (
        {},
        [],
        {"redirect_uris": []},
        {"redirect_uris": [LOOPBACK] * 11},
        {"redirect_uris": [LOOPBACK, "http://a.example.com/"]},
        {"redirect_uris": ["https://a.example.com/" + "x" * 400] * 4},
    ):
        assert isinstance(registration(bad), NotTaken)


@given(st.text(), st.binary())
def test_no_text_a_program_sends_ends_in_an_exception(text: str, raw: bytes) -> None:
    """These are read before anybody is known."""
    for sent in (text, "limn-" + text, "limn-" + base64.urlsafe_b64encode(raw).decode().rstrip("=")):
        found = client_in(sent)
        assert found is None or found.id == sent
        asked_in("client_id=" + sent)
    redirect_in(text)


# ---------------------------------------------------------------- what anybody may read


def test_what_is_answered_before_anybody_is_known_is_this_and_no_more(home: Bench) -> None:
    """A new path here has to be put on this list by hand: none of these tells of a paper or a person."""
    assert set(home.home.web.unsigned) == {
        ("POST", "/api/agents/redeem"),
        ("GET", "/.well-known/oauth-protected-resource"),
        ("GET", "/.well-known/oauth-protected-resource/mcp"),
        ("GET", "/.well-known/oauth-authorization-server"),
        ("GET", "/.well-known/openid-configuration"),
        ("POST", "/oauth/register"),
        ("POST", "/oauth/token"),
        ("GET", "/setup"),
    }
    paper = home.add("secret-title")
    for method, path in home.home.web.unsigned:
        said = home.ask(method, path, None).body.decode()
        assert paper not in said
        assert "@example.com" not in said
        assert home.ask(method, path, None, headers={"Host": "evil.example.com"}).status == 403
        assert home.ask(method, path, None, body=b"x" * 9000).status == 413


def test_the_setup_text_names_this_home(home: Bench) -> None:
    """An agent is given this address and connects itself."""
    answer = home.get("/setup", None)
    text = answer.body.decode()
    assert answer.headers["Content-Type"].startswith("text/markdown")
    assert "claude mcp add --scope user --transport http limn %s/mcp" % HOME in text
    assert '{"mcpServers": {"limn": {"url": "%s/mcp"}}}' % HOME in text
    assert "{address}" not in text
