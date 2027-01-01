"""The protocol's messages and the tools' arguments, read into values."""

import json

import pytest
from hypothesis import given, strategies as st

from limn.connect.mcp_parse import Batch, Malformed, Notification, Request, Response, read_message
from limn.connect.pin_answer_parse import MOST, Changed, NotPins, PinPage, change_answer, pin_answer, pins_answer
from limn.connect.tools_parse import TOOLS, BadArguments, ClosePin, ListPins, NoSuchTool, tool_call


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"{", -32700),
        (b"\xff\xfe", -32700),
        (b'{"jsonrpc": "2.0", "id": 1, "id": 2, "method": "ping"}', -32700),
        (b'{"jsonrpc": "2.0", "id": NaN, "method": "ping"}', -32700),
        (b"[" * 200_000, -32700),
        (b"[]", -32600),
        (b"3", -32600),
        (b'{"id": 1, "method": "ping"}', -32600),
        (b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', -32600),
        (b'{"jsonrpc": "2.0", "id": 1.5, "method": "ping"}', -32600),
        (b'{"jsonrpc": "2.0", "id": true, "method": "ping"}', -32600),
        (b'{"jsonrpc": "2.0", "id": 1}', -32600),
        (b'{"jsonrpc": "2.0", "id": 1, "method": 5}', -32600),
        (b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]}', -32602),
    ],
)
def test_each_malformed_message_has_its_error_code(raw, code):
    """The codes of JSON-RPC 2.0."""
    found = read_message(raw)
    assert isinstance(found, Malformed)
    assert found.code == code


def test_messages_are_told_apart():
    """A request has an id, a notification none, and an answer no method."""
    assert read_message(b'{"jsonrpc":"2.0","id":"a","method":"ping"}') == Request("a", "ping", {})
    assert read_message(b'{"jsonrpc":"2.0","method":"x","params":{"a":1}}') == Notification("x", {"a": 1})
    assert read_message(b'{"jsonrpc":"2.0","id":1,"result":{}}') == Response()
    assert read_message(b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]') == Batch((Request(1, "ping", {}),))


JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(), inner, max_size=4),
)


@given(st.binary() | JSON.map(lambda value: json.dumps(value).encode()))
def test_no_line_ends_in_an_exception(raw):
    """Whatever an agent's program writes."""
    read_message(raw)


@given(st.sampled_from([str(tool["name"]) for tool in TOOLS] + ["x"]), st.dictionaries(st.text(), JSON), JSON)
def test_any_arguments_are_a_call_or_a_refusal(name, more, value):
    """A model writes the arguments."""
    for key in ("pin", "base_rev", "changes", "paper", "text"):
        tool_call(name, {**more, key: value})
        tool_call(name, {"pin": 1, "base_rev": 1, "reply": "x", "text": "x", "eta_min": 1, key: value})


def test_arguments_are_checked_against_what_the_tool_says():
    """The first fault is named, so the model can repair it."""
    assert tool_call("nothing", {}) == NoSuchTool()
    assert tool_call("list_pins", {}) == ListPins(None, None, 0)
    good = {"pin": 1, "base_rev": 0, "reply": "Done.", "changes": [{"file": "a.tex", "lo": 1, "hi": 2}]}
    assert isinstance(tool_call("close_pin", good), ClosePin)
    for name, bad, says in (
        ("list_papers", {"x": 1}, "unknown argument `x`"),
        ("read_pin", {}, "`pin`"),
        ("read_pin", {"pin": "1"}, "`pin`"),
        ("read_pin", {"pin": True}, "`pin`"),
        ("claim_pin", {"pin": 1, "base_rev": 0, "eta_min": 241}, "`eta_min`"),
        ("claim_pin", {"pin": 1, "eta_min": 5}, "`base_rev`"),
        ("reply_to_pin", {"pin": 1, "text": " "}, "`text`"),
        ("reply_to_pin", {"pin": 1, "text": "x" * 1001}, "`text`"),
        ("close_pin", {"pin": 1, "base_rev": 0}, "`reply`"),
        ("close_pin", {**good, "changes": [{"file": "a", "lo": 3, "hi": 2}]}, "`lo`"),
        ("close_pin", {**good, "changes": [{"file": "a", "lo": 1, "hi": 2, "x": 1}]}, "`x`"),
        ("close_pin", {**good, "changes": good["changes"] * 51}, "50"),
    ):
        refused = tool_call(name, bad)
        assert isinstance(refused, BadArguments), (name, bad)
        assert says in refused.why


def body(value: object) -> bytes:
    """A response body."""
    return json.dumps(value).encode()


def test_a_long_list_comes_in_pages_that_miss_nothing():
    """Each answer fits an agent's context, and `after` goes on where it ended."""
    pins = [{"id": number, "rev": 1, "note": "x" * 5000, "boxes": [[0] * 9] * 99} for number in range(300, 0, -1)]
    seen: list[object] = []
    after: int | None = 0
    while after is not None:
        page = pins_answer(body(pins), None, after)
        assert isinstance(page, PinPage)
        assert len(json.dumps(page.rows)) < MOST + 2000
        assert page.total == 300 - len(seen)
        seen += [row["id"] for row in page.rows]
        after = page.after
    assert seen == list(range(1, 301))


def test_a_long_conversation_loses_its_oldest_entries_and_says_so():
    """The newest word is the one to act on."""
    thread = [{"id": number, "text": "y" * 900, "by": {"name": "Bob", "pic": "p"}} for number in range(200)]
    shown = pin_answer(body({"pin": {"id": 1, "note": "n", "thread": thread, "boxes": [1]}}))
    assert isinstance(shown, dict)
    kept = shown["thread"]
    assert isinstance(kept, list)
    assert kept[-1] == {"id": 199, "text": "y" * 900, "by": {"name": "Bob"}}
    assert shown["earlier_thread_entries_left_out"] == 200 - len(kept)
    assert "boxes" not in shown
    assert len(json.dumps(shown)) <= MOST


def test_closing_a_closed_pin_again_is_told_from_closing_it():
    """The server answers both with `ok`, and an agent would report work nobody sees."""
    answer = body({"ok": True, "pin": {"id": 1, "close_reply": "By another"}, "state": "done"})
    changed = change_answer(answer, "Mine")
    assert isinstance(changed, Changed)
    assert changed.closed_before
    changed = change_answer(answer, "By another ")
    assert isinstance(changed, Changed)
    assert not changed.closed_before


@given(JSON)
def test_any_answer_of_a_server_is_read_or_told_apart(value):
    """A record of a later version, or of another program."""
    for answer in (
        value,
        [value],
        {"pin": value},
        {"ok": True, "pin": value},
        [{"id": 1, "note": value, "thread": [value]}],
    ):
        raw = json.dumps(answer).encode()
        assert isinstance(pins_answer(raw, None, 0), (PinPage, NotPins))
        pin_answer(raw)
        change_answer(raw)
