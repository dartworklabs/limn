"""What a home answers, and which of its papers a working directory is."""

import json
from pathlib import PurePosixPath

import pytest
from hypothesis import given, strategies as st

from limn.connect.home_answer_parse import (
    ListedPaper,
    NotAHome,
    Redeemed,
    Refusal,
    papers_answer,
    redeem_answer,
    refusal_answer,
)
from limn.connect.paper_rules import NoPaper, OnePaper, SeveralPapers, paper_here
from limn.connect.values import (
    Checkout,
    HomeAddress,
    HostName,
    KnownPaper,
    PaperAt,
    PaperId,
    PortNumber,
    Repository,
)

HOME = HomeAddress("https", HostName("limn.example.ts.net"), PortNumber(443))
TOKEN = "limn_" + "a" * 43


def listed(name: str, repository: str | None, main: str) -> KnownPaper:
    """One paper of HOME."""
    return KnownPaper(
        PaperAt(HOME, PaperId(name)), None if repository is None else Repository(repository), PurePosixPath(main)
    )


def here(folder: str = ".", repository: str = "example/heat-pump") -> Checkout:
    """A working directory `folder` of a clone of `repository`."""
    return Checkout(Repository(repository), PurePosixPath(folder))


def test_the_one_paper_of_the_repository_is_the_one():
    """Wherever in the clone the agent works: one paper needs no more to tell it."""
    paper = listed("heat-pump", "example/heat-pump", "paper/main.tex")
    others = [listed("x", "example/other", "paper/main.tex"), listed("y", None, "main.tex")]
    assert paper_here([*others, paper], here("code")) == OnePaper(paper)
    assert paper_here(others, here()) == NoPaper()


def test_the_manuscript_folder_tells_two_papers_of_one_repository_apart():
    """The deepest folder around the working directory is the paper; above both folders nothing tells."""
    one = listed("one", "example/heat-pump", "one/main.tex")
    two = listed("two", "example/heat-pump", "two/main.tex")
    assert paper_here([one, two], here("one")) == OnePaper(one)
    assert paper_here([one, two], here("two/figures")) == OnePaper(two)
    assert paper_here([one, two], here()) == SeveralPapers((one, two))
    assert paper_here([one, two], here("code")) == SeveralPapers((one, two))


def test_a_manuscript_below_the_working_directory_counts_too():
    """At the top of a repository with a paper and its supplement in folders of their own, neither is meant alone."""
    paper = listed("paper", "example/heat-pump", "main.tex")
    supplement = listed("supplement", "example/heat-pump", "supplement/main.tex")
    assert paper_here([paper, supplement], here("supplement")) == OnePaper(supplement)
    assert paper_here([paper, supplement], here("sections")) == OnePaper(paper)
    assert paper_here([paper, supplement], here()) == SeveralPapers((paper, supplement))


def test_one_repository_on_two_homes_is_ambiguous():
    """A pin of the wrong home must not be closed."""
    other = HomeAddress("https", HostName("other.example.ts.net"), PortNumber(443))
    one = listed("heat-pump", "example/heat-pump", "main.tex")
    two = KnownPaper(PaperAt(other, PaperId("heat-pump")), one.repository, one.main)
    assert paper_here([one, two], here()) == SeveralPapers((one, two))


PAPER = {
    "id": "heat-pump",
    "url": "/p/heat-pump/",
    "title": "Heat\u0007 pump",
    "main": "paper/main.tex",
    "repository": "Example/Heat-Pump",
    "state": "ready",
    "open": 3,
    "review": 1,
    "answering": True,
    "new_field": {"x": 1},
}


def test_a_list_of_papers_is_read_and_unknown_fields_are_left():
    """The contract only grows."""
    found = papers_answer(json.dumps({"papers": [PAPER, {"id": "../x"}, 3]}).encode(), HOME)
    assert isinstance(found, tuple)
    (one,) = found
    assert isinstance(one, ListedPaper)
    assert one.known == listed("heat-pump", "example/heat-pump", "paper/main.tex")
    assert one.shown["address"] == "https://limn.example.ts.net/p/heat-pump"
    assert one.shown["title"] == "Heat pump"
    assert one.shown["open"] == 3
    assert "new_field" not in one.shown


@pytest.mark.parametrize("body", [b"", b"<html>", b"[]", b"{}", b'{"papers": 1}', b"\xff", b"[" * 100_000])
def test_another_server_gives_no_list(body):
    """A page of some other program is not a list with nothing in it."""
    assert papers_answer(body, HOME) == NotAHome()


def test_a_redeemed_code_gives_a_token_that_no_repr_shows():
    """A traceback prints reprs."""
    body = {"token": TOKEN, "id": "t1", "login": "alice@example.com", "name": "Alice", "address": "x"}
    redeemed = redeem_answer(json.dumps(body).encode())
    assert isinstance(redeemed, Redeemed)
    assert redeemed.token.text == TOKEN
    assert redeemed.person == "Alice"
    assert TOKEN not in repr(redeemed)


@pytest.mark.parametrize("token", [None, 3, "", "secret", TOKEN + "\r\nX: 1", "limn_" + "a" * 600])
def test_an_answer_without_a_usable_token_is_no_home(token):
    """What is not a token must not become a header or a file."""
    assert redeem_answer(json.dumps({"token": token}).encode()) == NotAHome()


def test_a_refusal_gives_its_sentence_on_one_line():
    """It is printed on a terminal, where control characters act."""
    assert refusal_answer(b'{"error": "a\\u001b[2J\\nb", "reason": "too_old"}') == Refusal("a [2J b", "too_old")
    assert refusal_answer(b'{"error": "claimed"}') == Refusal("claimed", "")
    assert refusal_answer(b"<html>") is None
    assert refusal_answer(b'{"ok": false}') is None


@given(
    st.recursive(
        st.none() | st.booleans() | st.integers() | st.text(), lambda x: st.lists(x) | st.dictionaries(st.text(), x)
    )
)
def test_any_json_is_read_or_told_apart(value):
    """A server with a bug ends no command with a traceback."""
    for body in (value, {"papers": [value]}, {"papers": [{**PAPER, "main": value, "title": value}]}, {"token": value}):
        raw = json.dumps(body).encode()
        papers_answer(raw, HOME)
        redeem_answer(raw)
        refusal_answer(raw)
