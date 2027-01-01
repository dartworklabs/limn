"""One manuscript is served in one place: what a home asks before it takes a paper, and the tokens it makes and takes."""

import json
import subprocess
from pathlib import Path

import pytest

from limn.administration.document_claims_parse import ClaimsMalformed, origin_text, parse_origin
from limn.administration.document_claims_rules import Origin
from limn.administration.home_claims_application import instance_serving, paper_claimed
from limn.administration.token_state import AgentOf, ForPaper, token_create, tokens_adopt
from limn.security.access import load_tokens, token_hash
from limn.security.token_parse import TokenRow

HOME = "https://limn.example.ts.net"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A repository with a manuscript in the folder paper."""
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (tmp_path / "repo" / "paper").mkdir()
    (tmp_path / "repo" / "paper" / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\\end{document}\n"
    )
    return tmp_path / "repo"


def claim(repository: Path, url: str, *documents: str) -> None:
    """Commit who serves the documents."""
    (repository / ".limn").mkdir(exist_ok=True)
    instances = [{"url": url, "label": "Paper", "documents": list(documents)}]
    (repository / ".limn" / "claims.json").write_text(json.dumps({"format": "limn-claims/1", "instances": instances}))


def claimed(repository: Path, home: str | None = HOME, former: str | None = None) -> str | None:
    """Why the home may not serve the manuscript as the paper heat."""
    return paper_claimed(home, repository / "paper", ("--main=main.tex",), "heat", former)


# ---------------------------------------------------------------- the claims of a repository


def test_an_address_may_name_a_paper_of_a_home() -> None:
    """It is that paper's alone, and is written as it was read; any other path says nothing."""
    named = parse_origin(HOME + "/p/heat/")
    assert isinstance(named, Origin)
    assert (named.paper, origin_text(named)) == ("heat", HOME + "/p/heat/")
    assert named != parse_origin(HOME + "/") and named != parse_origin(HOME + "/p/other/")
    for other in ("/p/", "/p/Heat/", "/p/heat/x", "/q/heat/"):
        assert parse_origin(HOME + other) == parse_origin(HOME + "/"), other
    assert isinstance(parse_origin(HOME + "/p/heat/?a=1"), ClaimsMalformed)


def test_a_manuscript_nobody_claims_may_be_taken(repository: Path) -> None:
    """With and without a claims file, and when the claim is about another document."""
    assert claimed(repository) is None
    claim(repository, "https://other.example.ts.net:8443/", "paper/review.tex")
    assert claimed(repository) is None


def test_a_manuscript_that_another_server_claims_stays_there(repository: Path) -> None:
    """Another server, this home's own root, and another paper of this home."""
    for url in ("https://other.example.ts.net:8443/", HOME + "/", HOME + "/p/other/"):
        claim(repository, url, "paper/main.tex")
        assert url in (claimed(repository) or ""), url


def test_a_claim_of_this_paper_is_no_obstacle(repository: Path) -> None:
    """By its address here, or by the one it had before it came, until the repository is changed."""
    claim(repository, HOME + "/p/heat/", "paper/main.tex")
    assert claimed(repository) is None
    old = "https://limn.example.ts.net:8555/"
    claim(repository, old, "paper/main.tex")
    assert claimed(repository) is not None
    assert claimed(repository, former=old) is None


def test_a_home_that_does_not_know_its_address_still_starts_its_papers(repository: Path) -> None:
    """A claim of a paper of this id is taken for its own; one of another server is not."""
    claim(repository, HOME + "/p/heat/", "paper/main.tex")
    assert claimed(repository, home=None) is None
    claim(repository, "https://other.example.ts.net:8443/", "paper/main.tex")
    assert claimed(repository, home=None) is not None


def test_a_claims_file_that_cannot_be_read_stops_the_paper(repository: Path) -> None:
    """Nobody knows then who serves it."""
    (repository / ".limn").mkdir()
    (repository / ".limn" / "claims.json").write_text("{")
    assert "claims.json" in (claimed(repository) or "")


# ---------------------------------------------------------------- instances of this account


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder of this account's instances."""
    made = tmp_path / "config"
    made.mkdir()
    monkeypatch.setenv("LIMN_CONFIG_DIR", str(made))
    monkeypatch.delenv("LIMN_SOURCE_DIR", raising=False)
    return made


def test_an_instance_that_serves_the_file_is_found(repository: Path, config: Path) -> None:
    """By the file itself, whatever folder either names."""
    main = ("--main=main.tex",)
    assert instance_serving(repository / "paper", main, None, "main.tex") is None
    (config / "pump.env").write_text("MANUSCRIPT=%s\nMAIN=main.tex\nPORT=18555\n" % (repository / "paper"))
    assert instance_serving(repository / "paper", main, None, "main.tex") == "pump"
    assert instance_serving(repository, ("--doc=main=본문:.::paper/main.tex",), None, "paper/main.tex") == "pump"
    (repository / "paper" / "other.tex").write_text("\\documentclass{article}\n")
    assert instance_serving(repository / "paper", ("--main=other.tex",), None, "other.tex") is None


def test_an_instance_of_another_clone_is_found_by_its_repository(tmp_path: Path, config: Path) -> None:
    """The home fetches a copy of its own, so the file is another one; the repository and the path in it are the same."""
    clone = tmp_path / "clone"
    (clone / "paper").mkdir(parents=True)
    (clone / "paper" / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\\end{document}\n")
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    remote = "git@github.com:Example/Heat-Pump.git"
    subprocess.run(["git", "-C", str(clone), "remote", "add", "origin", remote], check=True)
    (config / "pump.env").write_text("MANUSCRIPT=%s\nMAIN=main.tex\nPORT=18555\n" % (clone / "paper"))
    assert instance_serving(tmp_path, (), "example/heat-pump", "paper/main.tex") == "pump"
    for repository, main in (("example/heat-pump", "notes/main.tex"), ("example/other", "paper/main.tex")):
        assert instance_serving(tmp_path, (), repository, main) is None


# ---------------------------------------------------------------- tokens


def test_a_token_says_whose_it_is(tmp_path: Path) -> None:
    """A person's agent on a computer, whose name makes the token's, or one paper; neither is a word in the other."""
    told: list[dict[str, object]] = []

    def audit(_action: str, details: object) -> bool:
        """Keep what is recorded."""
        assert isinstance(details, dict)
        told.append(details)
        return True

    of_agent, plain = token_create(tmp_path, None, audit, AgentOf("alice@example.com", "Alice's laptop"))
    for_paper, _ = token_create(tmp_path, None, audit, ForPaper("heat"))
    assert (of_agent["owner"], of_agent["device"]) == ("alice@example.com", "Alice's laptop")
    assert of_agent["name"] == "Alice-s-laptop" and "paper" not in of_agent
    assert for_paper["paper"] == "heat" and "owner" not in for_paper
    assert told[0]["owner"] == "alice@example.com" and told[1]["paper"] == "heat"
    assert plain not in json.dumps(told) and token_hash(plain) not in json.dumps(told)
    assert [row["id"] for row in load_tokens(tmp_path)] == [of_agent["id"], for_paper["id"]]


def test_tokens_that_are_taken_over_are_limited_and_come_once(tmp_path: Path) -> None:
    """A name that is taken gets a number. Doing it again adds none, and none of the home's own changes."""
    own, _ = token_create(tmp_path, "agent", lambda *_: True)
    rows: list[TokenRow] = [
        {"id": own["id"], "name": "agent", "hash": token_hash("limn_x"), "created": "2026-01-01 00:00:00"},
        {"id": "bbbb2222", "name": "ci", "hash": token_hash("limn_y"), "created": "2026-01-01 00:00:00"},
    ]
    for _ in range(2):
        assert tokens_adopt(tmp_path, rows, "pump", lambda *_: True) == 2
    held = load_tokens(tmp_path)
    assert [(row["name"], row.get("paper")) for row in held] == [("agent", None), ("agent-2", "pump"), ("ci", "pump")]
    assert len({row["id"] for row in held}) == 3
