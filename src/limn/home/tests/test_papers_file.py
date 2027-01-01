"""papers.json: what is written is read again, and nothing that is there is ever lost."""

import json
from pathlib import Path

import pytest

from limn.home.papers_parse import NotPapers, document_of, papers_in
from limn.home.papers_store import PapersUnusable, Registry
from limn.home.values import (
    Branch,
    BuildRoot,
    Connecting,
    Failed,
    FolderSource,
    Former,
    GithubSource,
    InstanceName,
    Login,
    MainFile,
    Moment,
    Origin,
    Paper,
    PaperId,
    Papers,
    PinsSeen,
    Port,
    Ready,
    ReasonCode,
    Removed,
    RepositoryName,
    RepositoryNumber,
    ServeArg,
    Title,
    Url,
    Words,
)

GITHUB = GithubSource(RepositoryNumber(12), RepositoryName("example/heat-pump"), Branch("main"))


def paper(wanted: str, standing: object, source: object = GITHUB, **more: object) -> Paper:
    """A paper with its id and standing."""
    return Paper(
        PaperId(wanted),
        standing,
        source,
        MainFile("paper/main.tex"),
        BuildRoot("paper"),
        Title("열펌프"),
        Login("alice@example.com"),
        Moment("2027-01-01 09:00:00"),
        **more,
    )


EVERY = Papers(
    (
        paper("a", Connecting()),
        paper("b", Failed(ReasonCode("fetch_failed"), Words("받지 못했습니다."))),
        paper(
            "c",
            Ready(),
            FolderSource(Path("/srv/papers/c"), pulled=True),
            origin=Origin(InstanceName("c-old"), Path("/srv/limn/c-old/state"), PinsSeen("0" * 64)),
            serve_args=(ServeArg("--label"), ServeArg("C")),
        ),
        paper("d", Removed(), former=Former(Url("https://limn.example.ts.net:18301"), Port(18301))),
    )
)


def test_the_papers_survive_the_file(tmp_path: Path) -> None:
    """Every standing and source, in order, private to this account."""
    Registry(tmp_path).change(lambda _: EVERY)
    assert Registry(tmp_path).now() == EVERY
    assert (tmp_path / "papers.json").stat().st_mode & 0o777 == 0o600


def test_fields_of_a_newer_version_stay() -> None:
    """A field this version does not know, in the file or in a paper, is written back."""
    document = document_of(EVERY)
    document["later"] = {"a": [1]}
    document["papers"][0]["stars"] = 3
    read = papers_in(json.loads(json.dumps(document)))
    assert isinstance(read, Papers)
    assert document_of(read) == document


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "../x"),
        ("id", "A"),
        ("main", "/etc/passwd"),
        ("main", "../x.tex"),
        ("main", "a/../../x.tex"),
        ("build_root", ""),
        ("state", "asleep"),
        ("source", {"kind": "github", "name": "x", "branch": "main"}),
        ("source", {"kind": "folder", "folder": "x"}),
        ("serve_args", [1]),
        ("former", {"port": 0}),
        ("instance", "pump"),
        ("instance", {"name": "pump", "state": "state", "pins": "0"}),
    ],
)
def test_an_entry_that_cannot_be_used_refuses_the_file(field: str, value: object) -> None:
    """The home starts with all of its papers or not at all."""
    document = document_of(EVERY)
    document["papers"][1][field] = value
    assert isinstance(papers_in(document), NotPapers)


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"schema": "limn-papers/2", "papers": []}', "\x00"])
def test_a_file_that_is_no_list_is_never_written_over(tmp_path: Path, text: str) -> None:
    """The home does not start, and the file stays as it is."""
    (tmp_path / "papers.json").write_text(text)
    with pytest.raises(PapersUnusable):
        Registry(tmp_path)
    assert (tmp_path / "papers.json").read_text() == text


def test_two_papers_never_share_an_id() -> None:
    """A file with one id twice is refused."""
    document = document_of(EVERY)
    document["papers"].append(document["papers"][0])
    assert isinstance(papers_in(document), NotPapers)


def test_a_step_that_raises_changes_nothing(tmp_path: Path) -> None:
    """A refusal inside a change leaves the file and the memory."""
    registry = Registry(tmp_path)
    registry.change(lambda _: EVERY)

    def refuse(_: Papers) -> Papers:
        """A rule that says no."""
        raise LookupError

    with pytest.raises(LookupError):
        registry.change(refuse)
    assert registry.now() == Registry(tmp_path).now() == EVERY
