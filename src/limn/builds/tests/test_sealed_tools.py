"""The tools of a sealed run: every one that reads what a paper made runs in a container, or the run does not start.

The programs of this machine that stand on PATH here write down that they were called, and a program in docker's place
says what a real one would. test_sealed_containers.py does the same with real containers.

Run: uv run pytest -q src/limn/builds/tests/test_sealed_tools.py
"""

import os
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from limn.builds import office_build_service
from limn.builds.compiler_run import CompilerFailed
from limn.builds.office_container_service import start_office
from limn.builds.page_validity import latex_tools
from limn.builds.tex_container_service import (
    POPPLER,
    TexContainers,
    container_name,
    image_name as tex_image,
    runs_in_container,
    start_tex,
)
from limn.builds.tex_rules import TexMode
from limn.runtime.documents import Doc, RunPaths
from limn.runtime.startup import StartupRefused

from helpers_docker import calls, fake_docker, refusing_docker
from helpers_office import Para, hwpx

HOST_TOOLS = ("latexmk", "synctex", *POPPLER, "rhwp", "pdfunite", "sha256sum", "soffice", "pdftohtml")


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A machine that has every tool itself, each of which writes its name to the file `ran`; the folder of the tools."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for tool in HOST_TOOLS:
        (folder / tool).write_text("#!/bin/sh\necho %s >> '%s'\n" % (tool, tmp_path / "ran"))
        (folder / tool).chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    return folder


@pytest.fixture
def state(tmp_path: Path) -> Path:
    """The run's state folder."""
    (tmp_path / "state").mkdir()
    return tmp_path / "state"


Starts = Callable[[TexContainers | None | StartupRefused], TexContainers]


@pytest.fixture
def started() -> Iterator[Starts]:
    """Takes what a start answered, which must be containers, and ends them after the test."""
    all_of_them: list[TexContainers] = []

    def take(answer: TexContainers | None | StartupRefused) -> TexContainers:
        """The containers that were started."""
        assert isinstance(answer, TexContainers), answer
        all_of_them.append(answer)
        return answer

    yield take
    for containers in all_of_them:
        containers.close()


@pytest.mark.parametrize("mode", ["auto", "host", "docker"])
def test_latex_without_docker_is_refused_though_this_machine_has_it(host: Path, state: Path, mode: TexMode):
    """Falling back would run the paper's latexmkrc as this account."""
    refused = start_tex(mode, None, state, [state / "build"], sealed=True)
    assert isinstance(refused, StartupRefused)
    assert "no Docker answers" in refused.message
    assert "--tex" not in refused.message


def test_an_account_that_docker_turns_away_is_refused_with_what_to_do(host: Path, state: Path):
    """Starting Docker would not help it."""
    refusing_docker(host)
    for refused in (
        start_tex("auto", None, state, [state / "build"], sealed=True),
        start_office(["pdf"], state, sealed=True),
    ):
        assert isinstance(refused, StartupRefused)
        assert "this account may not use it" in refused.message


def test_an_image_that_cannot_be_made_is_a_refusal_in_every_mode(host: Path, state: Path, tmp_path: Path):
    """Docker answers, and has neither the image nor a way to it."""
    fake_docker(host, None, tmp_path / "log", known="nothing")
    refused = start_tex("auto", None, state, [state / "build"], sealed=True)
    assert isinstance(refused, StartupRefused) and tex_image() in refused.message


def test_a_container_that_does_not_start_is_a_refusal(host: Path, state: Path, monkeypatch: pytest.MonkeyPatch):
    """Nothing of it stays on PATH."""
    docker = host / "docker"
    docker.write_text(
        '#!/bin/sh\n[ "$1" = run ] && { echo \'no space left\' >&2; exit 125; }\n[ "$1" = exec ] && exit 1\necho sha256:1\n'
    )
    docker.chmod(0o755)
    for refused in (
        start_tex("host", None, state, [state / "build"], sealed=True),
        start_office(["pdf"], state, sealed=True),
    ):
        assert isinstance(refused, StartupRefused) and "no space left" in refused.message


@pytest.mark.parametrize("mode", ["auto", "host"])
def test_latex_and_poppler_run_in_containers_though_this_machine_has_both(
    host: Path, state: Path, tmp_path: Path, started: Starts, mode: TexMode
):
    """A page image is drawn from a PDF the paper's code wrote, so Poppler reads untrusted bytes as well. The office
    start has nothing left to do then."""
    fake_docker(host, "sha256:1", tmp_path / "log")
    started(start_tex(mode, None, state, [state / "build"], sealed=True))
    assert all(runs_in_container(tool) for tool in ("latexmk", "synctex", *POPPLER))
    assert start_office(["tex", "pdf", "typst"], state, sealed=True) is None
    runs: list[str] = []
    until = time.monotonic() + 15  # each is a process of its own, which writes that it was called when it gets to it
    while len(runs) < 2 and time.monotonic() < until:
        time.sleep(0.02)
        runs = [" ".join(call) for call in calls(tmp_path / "log") if call[0] == "run"]
    assert [container_name(state, role) in run for role, run in zip(("build", "read"), sorted(runs), strict=True)] == [
        True
    ] * 2


def test_the_end_of_the_run_does_not_bring_back_the_tools_of_this_machine(
    host: Path, state: Path, tmp_path: Path, started: Starts
):
    """A build still going on while the server stops would draw its pages with them."""
    fake_docker(host, "sha256:1", tmp_path / "log")
    started(start_tex("auto", None, state, [state / "build"], sealed=True)).close()
    assert all(runs_in_container(tool) for tool in ("latexmk", *POPPLER))


def test_an_ordinary_run_goes_on_using_the_tools_of_this_machine(host: Path, state: Path, tmp_path: Path):
    """A sealed run is asked for; nobody gets one by an update."""
    fake_docker(host, "sha256:1", tmp_path / "log")
    assert start_tex("auto", None, state, [state / "build"]) is None
    assert start_office(["pdf", "hwp"], state) is None
    assert not calls(tmp_path / "log")


def test_whether_to_build_again_is_judged_without_the_latex_of_this_machine(
    host: Path, state: Path, tmp_path: Path, started: Starts
):
    """Its package lists say nothing about a build in a container."""
    (host / "kpsewhich").write_text("#!/bin/sh\necho kpsewhich >> '%s'\n" % (tmp_path / "ran"))
    (host / "kpsewhich").chmod(0o755)
    src = tmp_path / "paper"
    src.mkdir()
    (src / "main.tex").write_text("x")
    paths = RunPaths(src, src / "main.tex", state)
    doc = Doc("main", "", "tex", src, src / "main.tex", paths=paths)
    latex_tools(doc, ())
    assert "kpsewhich" in (tmp_path / "ran").read_text()
    (tmp_path / "ran").unlink()
    fake_docker(host, "sha256:1", tmp_path / "log")
    started(start_tex("auto", None, state, [state / "build"], sealed=True))
    latex_tools(doc, ())
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize("kind", ["pdf", "figure", "typst", "hwp", "word"])
def test_pages_of_every_kind_are_drawn_in_a_container(
    host: Path, state: Path, tmp_path: Path, started: Starts, kind: str
):
    """A run without a LaTeX document gets Poppler from the image for office documents."""
    fake_docker(host, "sha256:1", tmp_path / "log", known="office")
    started(start_office([kind], state, sealed=True))
    assert all(runs_in_container(tool) for tool in POPPLER)


@pytest.mark.parametrize("kind", ["pdf", "typst", "hwp", "word"])
def test_pages_without_docker_are_refused_though_this_machine_has_poppler(host: Path, state: Path, kind: str):
    """A page would be drawn by a program that runs as this account."""
    refused = start_office([kind], state, sealed=True)
    assert isinstance(refused, StartupRefused) and "no Docker answers" in refused.message


def test_a_run_that_draws_no_page_needs_no_docker(host: Path, state: Path):
    """The browser draws Markdown and text."""
    assert start_tex("auto", None, state, [], sealed=True) is None
    assert start_office(["markdown", "text"], state, sealed=True) is None


def test_a_word_document_whose_image_is_missing_does_not_stop_a_paper(
    host: Path, state: Path, tmp_path: Path, started: Starts, monkeypatch: pytest.MonkeyPatch, capsys
):
    """A service manager started the server, so nobody would see the image being made. The TeX image draws the pages of
    the others, and the Word document says on its own screen what it needs."""
    monkeypatch.setenv("NOTIFY_SOCKET", "/nowhere")
    fake_docker(host, "sha256:1", tmp_path / "log", known="tex")
    started(start_office(["pdf", "word"], state, sealed=True))
    assert all(runs_in_container(tool) for tool in POPPLER)
    assert "limn para setup" in capsys.readouterr().out


def test_without_any_image_a_managed_server_is_refused_with_the_command_that_makes_it(
    host: Path, state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """No page could be drawn."""
    monkeypatch.setenv("NOTIFY_SOCKET", "/nowhere")
    fake_docker(host, None, tmp_path / "log")
    refused = start_office(["pdf", "word"], state, sealed=True)
    assert isinstance(refused, StartupRefused) and "limn para setup" in refused.message


def draw(tmp_path: Path, name: str, raw: bytes, sealed: bool) -> str:
    """Why an office document could not be drawn."""
    out = tmp_path / "out"
    (out / "src").mkdir(parents=True)
    (out / "src" / name).write_bytes(raw)
    made = office_build_service.draw_office("hwp", name, tmp_path, out, out / "src", 20, sealed=sealed).made
    assert isinstance(made, CompilerFailed)
    shutil.rmtree(out)
    return made.why


def test_an_office_document_is_never_drawn_by_the_programs_of_this_machine(host: Path, tmp_path: Path):
    """They are all there; without Docker the document is not drawn and says why."""
    os.environ["PATH"] += ":/usr/bin:/bin"
    paper = hwpx([Para("A paragraph.")])
    draw(tmp_path, "a.hwpx", paper, sealed=False)
    assert "rhwp" in (tmp_path / "ran").read_text(), "the test's own programs are not used"
    (tmp_path / "ran").unlink()
    assert "Docker" in draw(tmp_path, "a.hwpx", paper, sealed=True)
    assert not (tmp_path / "ran").exists()
