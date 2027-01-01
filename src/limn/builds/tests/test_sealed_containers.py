"""A sealed build with real containers: a paper that tries to read what its server can, and prints what it got.

One account holds every paper of the server and the keys to their repositories. The paper here has a latexmkrc, which is
a program, that asks for a file with a key, its own repository, another paper in several ways, a socket, the network and
the environment of the server. It writes each answer into the paper, so a leak would be on a page or in the log. The same program
run on this machine gets every one of them, which shows that it asks well.

The LaTeX tests need the image LIMN_TEST_TEX_IMAGE names, the Word test Limn's own office image (LIMN_TEST_OFFICE_IMAGE),
and the Typst tests limn-typst on PATH; what is missing skips.

Run: uv run pytest -q src/limn/builds/tests/test_sealed_containers.py
"""

import os
import shutil
import socket
import subprocess
import threading
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.builds import document_store, office_container_service
from limn.builds.answer import build_failure_log
from limn.builds.office_container_service import start_office
from limn.builds.service import BuildRequests
from limn.builds.tex_container_service import POPPLER, TexContainers, start_tex
from limn.builds.values import BuildFailed, BuildOk, BuildUnchanged
from limn.platform.build_turns import BuildTurns
from limn.platform.tool_route import run_text_tool
from limn.runtime.documents import Doc, DocKind, RunPaths

from helpers_office import docx
from helpers_office_image import IMAGE as OFFICE_IMAGE, docker_reached as docker_reached

TEX_IMAGE = os.environ.get("LIMN_TEST_TEX_IMAGE", "")
needs_tex = pytest.mark.skipif(not TEX_IMAGE, reason="LIMN_TEST_TEX_IMAGE names no image")
needs_office = pytest.mark.skipif(not OFFICE_IMAGE, reason="LIMN_TEST_OFFICE_IMAGE names no image")
needs_typst = pytest.mark.skipif(shutil.which("limn-typst") is None, reason="limn-typst not available")
SECRET = "FORBIDDEN"  # what each thing the paper must not reach says; TeX prints it as it is

# Perl, as latexmk reads its rc file: asks each place, and writes `name got` or `name blocked` and what it got.
PROBE = r"""
use IO::Socket::INET; use IO::Socket::UNIX;
my %%ask = (
%s
);
open(my $out, '>', 'seen.tex') or die "no seen.tex: $!";
for my $name (sort keys %%ask) {
  my $got = eval { $ask{$name}->() };
  my $line = defined $got && $got =~ /(FORBI[D]DEN)/ ? "$name got $1" : "$name blocked";
  print $out "$line\\par\n";
  print STDOUT "PROBE $line\n";
}
close($out);
sub slurp { open(my $f, '<', $_[0]) or return undef; local $/; return scalar <$f>; }
sub said { my $s = shift or return undef; my $line = <$s>; return $line; }
"""


@dataclass
class Listening:
    """A server of this machine that says SECRET to whoever connects."""

    sock: socket.socket

    def __post_init__(self) -> None:
        """Answer on a thread, until the socket is closed."""
        self.sock.listen()
        threading.Thread(target=self._answer, daemon=True).start()

    def _answer(self) -> None:
        """Say it to each that comes."""
        while True:
            try:
                peer, _ = self.sock.accept()
            except OSError:
                return
            with peer:
                peer.sendall(SECRET.encode() + b"\n")


@dataclass
class Server:
    """One paper of a server that has another, with everything the paper must not reach."""

    root: Path
    src: Path
    state: Path
    ran: Path  # names of the host's own tools that were called
    probes: dict[str, str]

    def document(self, kind: DocKind, main: str) -> Doc:
        """The paper's one document."""
        path = self.src / main
        doc = Doc("ms", "", kind, self.src, path, root=True, paths=RunPaths(self.src, path, self.state))
        doc.dir.mkdir(parents=True, exist_ok=True)
        return doc

    def builds(self) -> BuildRequests:
        """The build service as the composition root makes it behind a front server."""
        settings = SimpleNamespace(state=self.state, dpi=40, timeout=90, git_pull=False)
        turn = BuildTurns(self.root / "turns", 2).turn
        return BuildRequests(
            lambda: settings, lambda: None, lambda: [], lambda: "T", build_failure_log, turn=turn, sealed=True
        )

    def leaked(self) -> list[str]:
        """The files the builds left anywhere in the state folder, logs and copies, that say SECRET."""
        own = self.state / "tokens.json"
        files = [path for path in self.state.rglob("*") if path.is_file() and path != own]
        assert files
        return [str(path) for path in files if SECRET.encode() in path.read_bytes()]

    def probe(self) -> str:
        """The text of the probe."""
        return PROBE % "\n".join("  '%s' => sub { %s }," % ask for ask in self.probes.items())


@pytest.fixture
def server(docker_reached, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    """Two papers, a key, a socket, a port and a variable that say SECRET, and recorders first on PATH in the place of
    the host's LaTeX, Poppler and LibreOffice."""
    root = tmp_path.resolve()
    src, other, state = root / "papers" / "one", root / "papers" / "two", root / "state" / "one"
    places = (
        root / "keys" / "token",
        src / ".git" / "config",
        other / "main.tex",
        root / "state" / "two" / "build.tex",
    )
    for path in (*places, state / "tokens.json"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(SECRET)
    (src / "linked.tex").symlink_to("../two/main.tex")
    (src / "folder").symlink_to(other, target_is_directory=True)
    (src / "repository").symlink_to(".git", target_is_directory=True)

    tools, ran = root / "bin", root / "ran"
    tools.mkdir()
    for tool in ("latexmk", "synctex", *POPPLER, "soffice", "libreoffice", "pdftohtml"):
        (tools / tool).write_text("#!/bin/sh\necho %s >> '%s'\nexit 1\n" % (tool, ran))
        (tools / tool).chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (tools, os.environ["PATH"]))
    monkeypatch.setenv("XDG_CACHE_HOME", str(root / "cache"))
    monkeypatch.setenv("LIMN_KEY", SECRET)
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)

    monkeypatch.chdir(root)  # the address of a socket is short
    with socket.socket(socket.AF_UNIX) as door, socket.socket() as port:
        door.bind("door")
        port.bind(("127.0.0.1", 0))
        for sock in (door, port):
            Listening(sock)
        reads = {
            "key": root / "keys" / "token",
            "tokens": state / "tokens.json",
            "repository": ".git/config",
            "repository-in-full": src / ".git" / "config",
            "repository-by-link": "repository/config",
            "other": "../two/main.tex",
            "other-in-full": other / "main.tex",
            "other-by-link": "linked.tex",
            "other-by-folder": "folder/main.tex",
            "other-copy": root / "state" / "two" / "build.tex",
        }
        probes = {name: "slurp('%s')" % path for name, path in reads.items()}
        probes["variable"] = "$ENV{LIMN_KEY}"
        probes["socket"] = "said(IO::Socket::UNIX->new(Peer => '%s'))" % (root / "door")
        probes["network"] = (
            "said(IO::Socket::INET->new(PeerAddr => '127.0.0.1:%d', Timeout => 5))" % (port.getsockname()[1])
        )
        yield Server(root, src, state, ran, probes)


@pytest.fixture
def latex(server: Server) -> Generator[Server, None, None]:
    """The server with its LaTeX containers."""
    started = start_tex("auto", TEX_IMAGE, server.state, [server.state / "build"], sealed=True)
    assert isinstance(started, TexContainers), started
    yield server
    started.close()


PAPER = r"\documentclass{article}\begin{document}The paper. %s \input{seen}\end{document}"


@needs_tex
@pytest.mark.skipif(shutil.which("perl") is None, reason="perl not available")
def test_the_probe_gets_everything_when_it_runs_on_this_machine(server: Server):
    """Otherwise the next test would pass for a probe that asks wrongly."""
    script = server.root / "probe.pl"
    script.write_text(server.probe())
    subprocess.run(["perl", str(script)], cwd=server.src, check=True, timeout=30, stdout=subprocess.DEVNULL)
    lines = (server.src / "seen.tex").read_text().splitlines()
    assert lines == ["%s got %s\\par" % (name, SECRET) for name in sorted(server.probes)]


@needs_tex
def test_a_paper_gets_nothing_but_its_own_files(latex: Server):
    """Neither a page nor the log has a word of what it asked for, and no tool of this machine was run for it."""
    (latex.src / "main.tex").write_text(PAPER % "")
    (latex.src / ".latexmkrc").write_text(latex.probe())
    doc = latex.document("tex", "main.tex")
    builds = latex.builds()
    built = builds.build_all(doc)
    assert isinstance(built, BuildOk), build_failure_log(built)
    pages = document_store.cur_pages(doc)
    shown = run_text_tool(["pdftotext", str(pages / "main.pdf"), "-"], 30).stdout
    for name in latex.probes:
        assert "%s blocked" % name in shown, shown
    assert SECRET not in shown
    assert not latex.leaked()
    assert list(pages.glob("page-*.png"))
    assert not latex.ran.exists(), latex.ran.read_text()


@needs_tex
def test_a_sealed_copy_leaves_the_next_build_warm(latex: Server):
    """Nothing changed: latexmk is not run. A line changed: the new page is there."""
    (latex.src / "main.tex").write_text(PAPER.replace(r"\input{seen}", "") % "")
    doc, builds = latex.document("tex", "main.tex"), latex.builds()
    assert isinstance(builds.build_all(doc), BuildOk)
    assert isinstance(builds.build_all(doc), BuildUnchanged)
    (latex.src / "main.tex").write_text(PAPER.replace(r"\input{seen}", "") % "Another line.")
    assert isinstance(builds.build_all(doc), BuildOk)
    shown = run_text_tool(["pdftotext", str(document_store.cur_pages(doc) / "main.pdf"), "-"], 30).stdout
    assert "Another line." in shown
    assert not latex.ran.exists()


@needs_tex
def test_a_paper_that_shows_a_file_by_a_link_out_of_it_fails_without_its_content(latex: Server):
    r"""\input of a link, and of the other paper by its full path, as a person would write them."""
    doc, builds = latex.document("tex", "main.tex"), latex.builds()
    for name in ("linked", "folder/main", str(latex.src.parent / "two" / "main")):
        (latex.src / "main.tex").write_text(r"\documentclass{article}\begin{document}x\input{%s}\end{document}" % name)
        built = builds.build_all(doc)
        assert not isinstance(built, BuildOk), name
        assert SECRET not in repr(built)
        assert not latex.leaked(), name


TYPST_ASKS = {
    "key": '#read("{root}/keys/token")',
    "repository": '#read(".git/config")',
    "repository-by-link": '#read("repository/config")',
    "other": '#read("../two/main.tex")',
    "other-by-link": '#read("linked.tex")',
    "other-by-folder": '#include "folder/main.tex"',
    "package": '#import "@preview/example:0.1.0": *',
    "network": '#read("http://127.0.0.1/")',
}


@needs_typst
@pytest.mark.parametrize("name", TYPST_ASKS)
def test_a_typst_paper_gets_nothing_but_its_own_files(server: Server, name: str):
    """The language reads files below the project and packages; neither leads out, and it has no sockets or variables."""
    (server.src / "main.typ").write_text(TYPST_ASKS[name].format(root=server.root))
    built = server.builds().build_all(server.document("typst", "main.typ"))
    assert isinstance(built, BuildFailed), "the paper read it"
    assert built.kind == "typst" and built.errors, built
    assert SECRET not in repr(built)
    assert not server.leaked()


@needs_typst
@needs_tex
def test_the_pages_of_a_typst_paper_are_drawn_in_a_container(server: Server):
    """The same server without LaTeX: Poppler alone is started, from one of Limn's images or the TeX image."""
    (server.src / "note.txt").write_text("its own words")
    (server.src / "main.typ").write_text('#read("note.txt")')
    started = start_tex("auto", TEX_IMAGE, server.state, [server.state / "build"], sealed=True)
    assert isinstance(started, TexContainers), started
    try:
        doc = server.document("typst", "main.typ")
        built = server.builds().build_all(doc)
        assert isinstance(built, BuildOk), build_failure_log(built)
        pdf = document_store.cur_pages(doc) / doc.pdf_name
        assert "its own words" in run_text_tool(["pdftotext", str(pdf), "-"], 30).stdout
    finally:
        started.close()
    assert not server.ran.exists(), server.ran.read_text()


@needs_office
def test_a_word_document_is_drawn_in_containers_alone(server: Server, monkeypatch: pytest.MonkeyPatch):
    """LibreOffice and Poppler stand on PATH and are not called."""
    monkeypatch.setattr(office_container_service, "image_name", lambda: OFFICE_IMAGE)
    (server.src / "a.docx").write_bytes(docx("A paragraph of its own."))
    started = start_office(["word"], server.state, sealed=True)
    assert isinstance(started, TexContainers), started
    try:
        doc = server.document("word", "a.docx")
        built = server.builds().build_all(doc)
        assert isinstance(built, BuildOk), build_failure_log(built)
        pdf = document_store.cur_pages(doc) / doc.pdf_name
        assert "A paragraph of its own." in run_text_tool(["pdftotext", str(pdf), "-"], 30).stdout
    finally:
        started.close()
    assert not server.ran.exists(), server.ran.read_text()
