"""The MCP server of a home over HTTP: one message in, one answer out, whichever revision the client speaks."""

import base64
import hashlib
import json
from collections.abc import Mapping

import pytest

from limn.connect.served_service import Exchange, served_message
from limn.connect.tools_parse import SERVED_TOOLS
from limn.platform.server_call import Answer

from helpers_fake_home import paper, pin

HOME = "https://limn.example.ts.net"
MODERN = "2026-07-28"
META = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}


class Inside:
    """A home that is asked without a wire: its papers, and what it was asked."""

    def __init__(self) -> None:
        """One paper with one pin."""
        self.papers = [paper("heat-pump")]
        self.seen: list[tuple[str, str, dict[str, object]]] = []
        self.lost = False

    def __call__(self, method: str, path: str, body: bytes, _patience: float) -> Answer:
        """Answer as a home does."""
        self.seen.append((method, path, json.loads(body or b"{}")))
        if self.lost:
            raise ConnectionError("gone")
        if path == "/api/papers":
            return Answer(200, json.dumps({"papers": self.papers}).encode())
        if path == "/p/heat-pump/api/pins":
            return Answer(200, json.dumps([pin(3)]).encode())
        if path.startswith("/p/heat-pump/api/pins/3"):
            closed = pin(3, state="review", close_reply="Done.")
            return Answer(200, json.dumps({"ok": True, "pin": closed}).encode())
        return Answer(404, json.dumps({"error": "없는 논문입니다.", "reason": "no_such_paper"}).encode())


def post(message: object, inside: Inside | None = None, headers: Mapping[str, str] | None = None) -> Exchange:
    """Send one message, its headers as a client of the current revision writes them unless they are given."""
    raw = message if isinstance(message, bytes) else json.dumps(message).encode()
    if headers is None:
        headers = {}
        if isinstance(message, dict) and message.get("params", {}).get("_meta") == META:
            params = message["params"]
            headers = {"MCP-Protocol-Version": MODERN, "Mcp-Method": message["method"]}
            if name := params.get("name") or params.get("uri"):
                headers["Mcp-Name"] = name
    return served_message(HOME, "1.2.3", raw, headers.get, inside or Inside())


def ask(method: str, modern: bool = True, **params: object) -> dict[str, object]:
    """A request."""
    return {"jsonrpc": "2.0", "id": 7, "method": method, "params": {**params, **({"_meta": META} if modern else {})}}


def result(exchange: Exchange) -> dict[str, object]:
    """The result of an answer with 200."""
    assert exchange.status == 200, exchange
    assert isinstance(exchange.message, dict)
    return exchange.message["result"]


def tool(inside: Inside, name: str, modern: bool = True, **arguments: object) -> tuple[bool, str]:
    """Call a tool: whether it did what it was asked, and its text."""
    said = result(post(ask("tools/call", modern, name=name, arguments=arguments), inside))
    (content,) = said["content"]
    return not said["isError"], content["text"]


def test_half_a_character_is_refused_before_anything_is_done() -> None:
    """The answer could not be written, after the change was made."""
    inside = Inside()
    raw = json.dumps(ask("tools/call", False, name="list_papers", arguments={})).replace("7", '"\\ud800"').encode()
    assert post(raw, inside).status == 400
    assert inside.seen == []


def test_a_claim_says_where_the_paper_is_read_from() -> None:
    """An agent that commits and does not push would close a pin whose change nobody sees."""
    inside = Inside()
    ok, text = tool(inside, "claim_pin", paper="heat-pump", pin=3, base_rev=1, eta_min=5)
    assert ok
    assert "branch draft of example/heat-pump on GitHub" in text
    assert "Push" in text
    inside.papers = [paper("heat-pump", repository=None)]
    ok, text = tool(inside, "claim_pin", paper="heat-pump", pin=3, base_rev=1, eta_min=5)
    assert (ok, "Push" in text) == (True, False)


@pytest.mark.parametrize("modern", [True, False])
def test_a_client_of_either_kind_lists_and_calls_the_tools(modern: bool) -> None:
    """No request needs another one before it."""
    inside = Inside()
    assert [one["name"] for one in result(post(ask("tools/list", modern)))["tools"]] == [
        *("list_papers", "list_pins", "read_pin", "claim_pin", "reply_to_pin", "close_pin", "read_guide")
    ]
    ok, text = tool(inside, "list_pins", modern, repository="git@github.com:example/heat-pump.git")
    assert ok, text
    assert "Paper: %s/p/heat-pump" % HOME in text
    assert tool(inside, "close_pin", modern, repository="example/heat-pump", pin=3, base_rev=1, reply="Done.")[0]
    method, path, body = inside.seen[-1]
    assert (method, path) == ("POST", "/p/heat-pump/api/pins/3/close")
    assert (body["review"], body["reply"]) == (True, "Done.")


def test_an_older_client_gets_its_handshake_and_no_session() -> None:
    """It may send the next request to another process."""
    hello = post(ask("initialize", False, protocolVersion="2025-06-18", capabilities={}, clientInfo={}))
    assert result(hello)["protocolVersion"] == "2025-06-18"
    assert "read_guide" in result(hello)["instructions"]
    assert post({"jsonrpc": "2.0", "method": "notifications/initialized"}) == Exchange(202, None)
    assert result(post(ask("ping", False))) == {}


def test_the_paper_is_the_one_of_the_repository_and_never_a_guess() -> None:
    """The server sees no working directory, so it has to be told."""
    inside = Inside()
    for given, says in (
        ({}, "give `repository`"),
        ({"repository": "git@gitlab.com:example/heat-pump.git"}, "give `repository`"),
        ({"repository": "example/other"}, "no paper of that repository"),
        ({"repository": ""}, "`repository`"),
        ({"paper": "https://elsewhere.example.com/p/heat-pump"}, "is not this server"),
    ):
        ok, text = tool(inside, "list_pins", **given)
        assert (ok, says in text) == (False, True), text
    assert tool(inside, "list_pins", paper="heat-pump")[0]
    assert tool(inside, "list_pins", paper=HOME + "/p/heat-pump/")[0]
    inside.papers.append(paper("supplement", main="supplement/main.tex"))
    ok, text = tool(inside, "list_pins", repository="example/heat-pump")
    assert not ok
    assert HOME + "/p/supplement" in text
    assert not [asked for asked in inside.seen if asked[0] == "POST"]


def test_a_change_without_an_answer_says_that_it_may_be_done() -> None:
    """Sent again it would appear twice."""
    inside = Inside()
    inside.lost = True
    ok, text = tool(inside, "reply_to_pin", paper="heat-pump", pin=3, text="Yes.")
    assert (ok, "may have been made" in text) == (False, True)
    assert len(inside.seen) == 1


def test_each_error_has_the_status_the_transport_asks_for() -> None:
    """A client of the current revision tells by them whether the server is an older one."""
    listing = ask("tools/list")
    good = {"MCP-Protocol-Version": MODERN, "Mcp-Method": "tools/list"}
    call = ask("tools/call", name="list_papers", arguments={})
    named = {**good, "Mcp-Method": "tools/call"}
    encoded = "=?base64?%s?=" % base64.b64encode(b"list_papers").decode()
    other = ask("tools/list")
    other["params"]["_meta"] = {**META, "io.modelcontextprotocol/protocolVersion": "2030-01-01"}
    for message, headers, status, code in (
        (listing, good, 200, None),
        (listing, {}, 400, -32020),
        (listing, {**good, "Mcp-Method": "tools/call"}, 400, -32020),
        (listing, {**good, "MCP-Protocol-Version": "2025-06-18"}, 400, -32020),
        (call, named, 400, -32020),
        (call, {**named, "Mcp-Name": "list_pins"}, 400, -32020),
        (call, {**named, "Mcp-Name": encoded}, 200, None),
        (call, {**named, "Mcp-Name": "=?base64?%?="}, 400, -32020),
        (other, good, 400, -32022),
        (ask("nothing"), {**good, "Mcp-Method": "nothing"}, 404, -32601),
        (ask("nothing", False), {}, 404, -32601),
        (ask("tools/list", False), good, 400, -32600),
        (ask("tools/call", False, name="nothing", arguments={}), {}, 200, -32602),
        (b"{", {}, 400, -32700),
        ([ask("ping", False)], good, 400, -32600),
    ):
        got = post(message, headers=headers)
        told = got.message.get("error", {}).get("code") if isinstance(got.message, dict) else None
        assert (got.status, told) == (status, code), (message, headers)
    both = post([ask("ping", False), {"jsonrpc": "2.0", "method": "notifications/initialized"}], headers={})
    assert (both.status, len(both.message)) == (200, 1)


def test_metadata_that_is_not_whole_is_refused() -> None:
    """Every request of the current revision says what its client can do."""
    message = ask("tools/list")
    message["params"]["_meta"] = {"io.modelcontextprotocol/protocolVersion": MODERN}
    got = post(message, headers={"MCP-Protocol-Version": MODERN, "Mcp-Method": "tools/list"})
    assert (got.status, got.message["error"]["code"]) == (400, -32602)


def test_the_guide_is_a_tool_s_answer_and_a_skill_of_the_same_text() -> None:
    """Claude Code takes it as a skill; any other agent reads it with a tool."""
    about = result(post(ask("server/discover")))
    assert about["capabilities"]["extensions"] == {"io.modelcontextprotocol/skills": {}}
    assert "resources" in about["capabilities"]
    (skill,) = result(post(ask("skills/list")))["skills"]
    assert skill == result(post(ask("skills/get", uri=skill["uri"])))["skill"]
    assert (skill["frontmatter"]["name"], "핀 확인해줘" in skill["frontmatter"]["description"]) == ("pins", True)
    (file,) = skill["resources"]
    (content,) = result(post(ask("resources/read", uri=file["uri"])))["contents"]
    raw = content["text"].encode()
    assert (file["size"], file["digest"]) == (len(raw), "sha256:" + hashlib.sha256(raw).hexdigest())
    ok, text = tool(Inside(), "read_guide")
    assert ok
    assert content["text"].endswith(text)
    assert not text.startswith("---")
    missing = post(ask("resources/read", uri="skill://pins/../../etc/passwd"))
    assert missing.message["error"]["code"] == -32602
    assert result(post(ask("resources/list")))["resources"][0]["uri"] == skill["uri"]


def test_the_guide_names_only_tools_and_fields_there_are() -> None:
    """It is read by a model that has nothing else."""
    _, guide = tool(Inside(), "read_guide")
    names = {str(one["name"]) for one in SERVED_TOOLS}
    fields = {"repository", "paper", "assignee", "agent", "verdict", "note", "thread", "quote", "rel_path", "lo", "hi"}
    fields |= {"rev", "reply", "ref", "changes", "git remote get-url origin", ".hwp", ".hwpx", ".docx"}
    assert {word for word in guide.split("`")[1::2]} <= names | fields
