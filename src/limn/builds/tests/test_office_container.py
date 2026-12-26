"""limn.builds.office_container_service - where the tools for HWP and Word documents come from.

What the choice and startup say is tested with the machine's answers given; the command that starts a container is read
back through a program in docker's place. The `docker` tests draw real documents in the image LIMN_TEST_OFFICE_IMAGE
names (CI's office-container job makes Limn's own); without that variable they skip.

Run: uv run pytest -q src/limn/builds/tests/test_office_container.py
"""

import itertools
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from limn.builds import office_build_service, office_container_service as office, typst_parse
from limn.builds.compiler_run import CompilerFailed, Produced
from limn.builds.office_parse import coloured_pieces
from limn.builds.office_rules import MakeImage, NeedDocker, OfficeMachine, UseContainer, UseHost, choose_office_tools
from limn.builds.tex_container_service import (
    ACCESS_PAGE,
    Docker,
    command_folder,
    image_name as tex_image_name,
    runs_in_container,
    start_tex,
    write_command,
)
from limn.platform.docx_marking import marked_copy
from limn.runtime.startup import StartupRefused

from helpers_docker import refusing_docker
from helpers_office import Footnote, Para, Table, docx, hwp, hwpx
from helpers_office_image import IMAGE, docker_reached as docker_reached, in_image, needs_docker
from helpers_process import process_gone

# ---------------------------------------------------------------- the choice


def test_the_tools_on_path_come_first_and_the_image_only_with_a_docker_that_answers():
    """Every combination of what a machine can have, so no case is left to chance."""
    chosen = {found: choose_office_tools(OfficeMachine(*found)) for found in itertools.product((True, False), repeat=3)}
    assert chosen == {
        (True, True, True): UseHost(),
        (True, True, False): UseHost(),
        (True, False, True): UseHost(),
        (True, False, False): UseHost(),
        (False, True, True): UseContainer(),
        (False, True, False): MakeImage(),
        (False, False, True): NeedDocker(),
        (False, False, False): NeedDocker(),
    }


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """A machine whose PATH holds only the programs named, with a cache folder of the test's own: machine('rhwp', …)
    returns the programs' folder."""

    def make(*programs):
        """Put stubs of these programs on an otherwise empty PATH."""
        folder = tmp_path / "bin"
        folder.mkdir(exist_ok=True)
        for program in programs:
            (folder / program).write_text("#!/bin/sh\n")
            (folder / program).chmod(0o755)
        monkeypatch.setenv("PATH", str(folder))
        return folder

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))  # the commands of a run go there
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    return make


@pytest.mark.parametrize(
    ("kind", "programs", "enough"),
    [
        ("hwp", ("rhwp", "pdfunite", "sha256sum"), True),
        ("hwp", ("rhwp", "pdfunite", "shasum"), True),
        ("hwp", ("rhwp", "pdfunite"), False),
        ("hwp", ("pdfunite", "sha256sum"), False),
        ("word", ("soffice", "pdftohtml"), True),
        ("word", ("libreoffice", "pdftohtml"), True),
        ("word", ("soffice",), False),
        ("word", ("pdftohtml",), False),
    ],
)
def test_the_machine_needs_every_tool_of_the_kind(machine, kind, programs, enough):
    """A missing one would stop make.sh halfway, so the image is used instead."""
    machine(*programs)
    assert office.host_has(kind) is enough
    assert isinstance(office.find_tools(kind), office.OnHost) is enough


def fake_docker(folder: Path, image: str | None, log: Path, status: int = 0, known: str = "") -> Path:
    """A program in docker's place: it answers `version`, knows the images whose name holds `known` by the id given
    (None: not yet made), writes down every other call and ends a `run` with `status` - one that keeps a container open,
    whose first process is `cat`, when its input ends. `build` makes the image known. The file `images` beside it lists
    the images `image ls` finds."""
    program = folder / "docker"
    program.write_text(
        "#!%s\nimport json, os, sys\n"
        "args, image, made = sys.argv[1:], %r, %r\n"
        "if args[0] == 'version': print('29')\n"
        "elif args[:2] == ['image', 'inspect']:\n"
        "    if %r not in args[-1] or image is None and not os.path.exists(made): sys.exit(1)\n"
        "    print(image or 'sha256:made')\n"
        "elif args[0] == 'info': print('[]')\n"
        "elif args[:2] == ['image', 'ls']:\n"
        "    if os.path.exists(%r): print(open(%r).read())\n"
        "else:\n"
        "    open(%r, 'a').write(json.dumps(args) + '\\n')\n"
        "    if args[0] == 'build' or 'cat' in args: open(made, 'a').write(sys.stdin.read())\n"
        "    sys.exit(%d if args[0] == 'run' else 0)\n"
        % (sys.executable, image, str(folder / "made"), known, *[str(folder / "images")] * 2, str(log), status)
    )
    program.chmod(0o755)
    return program


def calls(log: Path) -> list[list[str]]:
    """The calls a fake docker wrote down."""
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_without_the_tools_the_advice_names_the_next_step(machine, tmp_path):
    """A person without Docker, one who has not made the image, and one who has: each gets one thing to do."""
    folder = machine()
    without = office.find_tools("hwp")
    assert isinstance(without, office.NoOfficeTools) and "Docker를 설치" in without.advice
    fake_docker(folder, None, tmp_path / "log")
    unmade = office.find_tools("hwp")
    assert isinstance(unmade, office.NoOfficeTools) and "Docker를 설치" not in unmade.advice
    assert "limn para setup" in without.advice and "limn para setup" in unmade.advice
    fake_docker(folder, "sha256:1", tmp_path / "log")
    assert office.find_tools("hwp") == office.InContainer(
        Docker(str(folder / "docker")), office.image_name(), "sha256:1"
    )


# ---------------------------------------------------------------- one run


@pytest.mark.parametrize("status", [0, 3])
def test_a_container_sees_the_work_folder_alone_and_has_no_network(tmp_path, status):
    """The document may be anyone's: nothing it makes a tool do reaches the network or the rest of the machine."""
    log = tmp_path / "log"
    docker = Docker(str(fake_docker(tmp_path, "sha256:1", log, status)))
    work = tmp_path / "my work"
    work.mkdir()
    done = office.InContainer(docker, "limn-office:x", "sha256:1").run(office.SCRIPT, ["hwp", office.FOLDER], work, 20)
    assert (done[0], done[2]) == (status, False)
    run, *after = calls(log)
    options, inside = run[: run.index("limn-office:x")], run[run.index("limn-office:x") + 1 :]
    assert "/script.sh" in inside[1] and inside[3:] == ["hwp", "/work"]
    assert options[options.index("--network") + 1] == "none"
    assert options[options.index("--cap-drop") + 1] == "ALL"
    mounts = [options[at + 1] for at, word in enumerate(options) if word == "--mount"]
    assert len(mounts) == 2
    assert str(work) in mounts[0] and "readonly" not in mounts[0]
    assert str(office.SCRIPT) in mounts[1] and "readonly" in mounts[1]
    name = options[options.index("--name") + 1]
    assert after == ([] if status == 0 else [["rm", "--force", name]])  # a run cut short leaves no container


def test_the_script_gets_the_folder_as_it_is_on_this_machine(tmp_path):
    """Outside a container there is no /work."""
    script = tmp_path / "say.sh"
    script.write_text('printf "%s|" "$@"; pwd\n')
    done = office.OnHost().run(script, ["word", office.FOLDER], tmp_path, 20)
    assert done == (0, "word|%s|%s\n" % (tmp_path, tmp_path), False)


@pytest.fixture
def slow_office(tmp_path, monkeypatch):
    """A soffice on PATH that goes on for a minute; the file its process id is written to."""
    folder = tmp_path / "bin"
    folder.mkdir()
    pid = tmp_path / "pid"
    (folder / "soffice").write_text('#!/bin/sh\necho $$ > "%s"\nexec sleep 60\n' % pid)
    (folder / "soffice").chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join((str(folder), os.environ["PATH"])))
    return pid


def running_office(pid: Path) -> int:
    """The process id slow_office wrote, once it runs."""
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if pid.exists() and pid.read_text().endswith("\n"):
            return int(pid.read_text())
        time.sleep(0.02)
    raise AssertionError("the tool did not start")


@pytest.mark.parametrize("sent", [signal.SIGTERM, signal.SIGKILL])
def test_a_tool_on_this_machine_ends_with_limn(slow_office, tmp_path, sent):
    """A server that is stopped or killed while LibreOffice draws leaves none running: the next server draws the same
    document again, and the two would share the machine until the first one's time is up."""
    code = (
        "import signal, sys\nfrom pathlib import Path\nfrom limn.builds import office_container_service as office\n"
        "import limn.platform.process\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "office.OnHost().run(office.SCRIPT, ['word', office.FOLDER], Path(sys.argv[1]), 60)\n"
    )
    work = tmp_path / "work"
    work.mkdir()
    limn = subprocess.Popen([sys.executable, "-c", code, str(work)])
    try:
        tool = running_office(slow_office)
        limn.send_signal(sent)
        limn.wait(20)
        gone = process_gone(tool)
        if not gone:
            os.kill(tool, signal.SIGKILL)
        assert gone, "LibreOffice goes on without Limn"
    finally:
        limn.kill()
        limn.wait()


def test_a_word_document_that_takes_too_long_is_late_and_not_damaged(slow_office, tmp_path):
    """The person reads that time ran out, not that LibreOffice could not draw the document."""
    work = tmp_path / "work"
    work.mkdir()
    status, _said, late = office.OnHost().run(office.SCRIPT, ["word", office.FOLDER], work, 1)
    assert (status, late) == (None, True)
    assert process_gone(running_office(slow_office))


# ---------------------------------------------------------------- startup


def test_a_server_without_such_documents_asks_nothing(machine, tmp_path, capsys):
    """LaTeX and Markdown servers never wait for Docker."""
    fake_docker(machine(), None, tmp_path / "log")
    assert office.start_office(["tex", "markdown"], tmp_path) is None
    assert (capsys.readouterr().out, calls(tmp_path / "log")) == ("", [])


def test_a_machine_with_every_tool_asks_nothing(machine, tmp_path, capsys):
    """Nothing of Docker is needed there, so a stopped daemon is no news."""
    fake_docker(
        machine("rhwp", "sha256sum", "soffice", "pdfunite", "pdftohtml", *office.POPPLER), None, tmp_path / "log"
    )
    assert office.start_office(["hwp", "word"], tmp_path) is None
    assert (capsys.readouterr().out, calls(tmp_path / "log")) == ("", [])


def test_startup_goes_on_without_docker_and_says_so(machine, tmp_path, capsys):
    """The other documents are served all the same."""
    machine()
    assert office.start_office(["tex", "hwp"], tmp_path) is None
    said = capsys.readouterr().out
    assert "need Docker" in said and "limn para setup" in said


def test_the_first_start_at_a_terminal_makes_the_image(machine, tmp_path, capfd):
    """One recipe on standard input and no folder: nothing of the machine goes into the image."""
    folder = machine(*office.POPPLER)
    fake_docker(folder, None, tmp_path / "log")
    assert office.start_office(["word"], tmp_path) is None
    assert calls(tmp_path / "log") == [["build", "-t", office.image_name(), "-"]]
    assert (folder / "made").read_bytes() == (office.IMAGE_DIR / "Dockerfile").read_bytes()
    said = capfd.readouterr().out
    assert "first time only" in said and "older" not in said


def test_an_image_that_cannot_be_made_points_to_dockers_reason(machine, tmp_path, capsys):
    """Without a network Docker prints a screen of package errors, and the last line is Limn's: it says where the reason
    is and that the start can be tried again, at every place that makes an image."""
    folder = machine()
    (folder / "docker").write_text('#!/bin/sh\ntest "$1" = version\n')
    (folder / "docker").chmod(0o755)
    (tmp_path / "build").mkdir()
    refused = start_tex("docker", None, tmp_path, [tmp_path / "build"])
    assert isinstance(refused, StartupRefused)
    office.start_office(["hwp"], tmp_path)
    for said in (refused.message, office.set_up_office() or "", capsys.readouterr().out):
        assert "Docker says why above" in said and "try again" in said


def test_an_image_made_after_an_update_names_the_ones_it_replaces(machine, tmp_path, capfd):
    """An update that needs another image leaves the old one, about 1 GB, and nobody would know. Only images Limn named
    are listed, never the one just made, and none is removed: another Limn of the computer may use it."""
    folder = machine(*office.POPPLER)
    fake_docker(folder, None, tmp_path / "log")
    old = "limn-office:0123456789ab"
    (folder / "images").write_text(
        "\n".join((office.image_name(), old, "limn-office:dev", "limn-office-x:0123456789ab"))
    )
    office.start_office(["word"], tmp_path)
    assert "docker image rm %s\n" % old in capfd.readouterr().out
    assert [call[0] for call in calls(tmp_path / "log")] == ["build"]


@pytest.mark.parametrize("kind", ["pdf", "figure", "typst"])
def test_a_document_that_only_needs_poppler_gets_it_from_docker(machine, tmp_path, kind, capfd):
    """A PDF alone on a machine with Docker and nothing else: the image is made, and the page tools come from it."""
    fake_docker(machine(), None, tmp_path / "log")
    containers = office.start_office([kind], tmp_path / "state")
    assert containers is not None
    try:
        assert ["build", "-t", office.image_name(), "-"] in calls(tmp_path / "log")
        assert all(shutil.which(tool) == str(containers.commands / tool) for tool in office.POPPLER)
    finally:
        containers.close()


def test_commands_of_an_earlier_run_do_not_hide_the_tools_of_this_computer(machine, tmp_path, monkeypatch, capfd):
    """The state folder was served from containers before; LaTeX and a part of Poppler were installed since. Only the
    command this run needs stands before the computer's own tools: the old ones lead to containers that are gone."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    folder = machine("latexmk", "synctex", "pdfinfo", "pdftoppm")
    fake_docker(folder, "sha256:1", tmp_path / "log")
    state = tmp_path / "state"
    for tool in ("latexmk", "synctex", *office.POPPLER):
        write_command(command_folder(state), tool, "docker", "limn-tex-gone", "sha256:0", in_folder=False)
    containers = office.start_office(["tex", "pdf"], state)
    assert containers is not None
    try:
        for tool in ("latexmk", "synctex", "pdfinfo", "pdftoppm"):
            assert shutil.which(tool) == str(folder / tool)
        assert shutil.which("pdftotext") == str(containers.commands / "pdftotext")
        assert not runs_in_container("latexmk")
    finally:
        containers.close()


def test_poppler_comes_from_the_tex_image_when_that_one_is_here(machine, tmp_path, capfd):
    """Nobody waits for a second image that would add nothing for a PDF."""
    fake_docker(machine(), "sha256:tex", tmp_path / "log", known="limn-tex:")
    containers = office.start_office(["pdf"], tmp_path / "state")
    assert containers is not None
    containers.close()
    done = calls(tmp_path / "log")
    assert not [call for call in done if call[0] == "build"]
    assert [call[-1] for call in done if call[0] == "run"] == [tex_image_name()]


@pytest.mark.parametrize("kind", ["pdf", "markdown"])
def test_a_document_whose_tools_are_here_asks_nothing(machine, tmp_path, kind, capsys):
    """Docker is no part of a machine with Poppler, nor of a text that the browser draws."""
    fake_docker(machine(*(office.POPPLER if kind == "pdf" else ())), None, tmp_path / "log")
    assert office.start_office([kind], tmp_path) is None
    assert (capsys.readouterr().out, calls(tmp_path / "log")) == ("", [])


def test_a_pdf_without_poppler_and_docker_says_what_to_install(machine, tmp_path, capsys):
    """The terminal is where a person looks when the page stays empty."""
    machine()
    assert office.start_office(["pdf"], tmp_path) is None
    said = capsys.readouterr().out
    assert "Poppler" in said and "Docker" in said and "HWP" not in said


@pytest.mark.parametrize("kind", ["hwp", "word", "pdf"])
def test_an_account_that_may_not_use_docker_is_told_so(machine, tmp_path, kind, capsys):
    """At the start, by `limn para setup` and in the panel of a failed build: starting Docker again would not help."""
    refusing_docker(machine())
    assert office.start_office([kind], tmp_path) is None
    told = [capsys.readouterr().out, office.set_up_office()]
    if kind != "pdf":
        tools = office.find_tools(kind)
        assert isinstance(tools, office.NoOfficeTools) and "권한이 없습니다" in tools.advice
        assert "Docker를 설치" not in tools.advice and ACCESS_PAGE in tools.advice
    for said in told:
        assert said is not None and "this account may not use it" in said and "start it" not in said


def test_a_managed_server_does_not_make_the_image(machine, tmp_path, monkeypatch, capsys):
    """Its log is where nobody looks while a start takes minutes: it names the command instead."""
    fake_docker(machine(), None, tmp_path / "log")
    monkeypatch.setenv("NOTIFY_SOCKET", "/run/notify")
    assert office.start_office(["hwp"], tmp_path) is None
    assert calls(tmp_path / "log") == []
    assert "limn para setup" in capsys.readouterr().out


# ---------------------------------------------------------------- real tools


@pytest.fixture
def drawn(docker_reached, tmp_path, monkeypatch):
    """Draw a document in a container of the image, each time as a new build of the same document."""
    image_id = Docker("docker").image_id(IMAGE)
    assert image_id is not None, IMAGE
    tools = office.InContainer(Docker("docker"), IMAGE, image_id)
    monkeypatch.setattr(office_build_service, "find_tools", lambda kind: tools)
    (tmp_path / "home").mkdir()
    turn = itertools.count()

    def draw(kind, name, raw, seconds=120):
        """The CompilerRun, and the folder it was left in."""
        out = tmp_path / ("build%d" % next(turn))
        (out / "src").mkdir(parents=True)
        (out / "src" / name).write_bytes(raw)
        ran = office_build_service.draw_office(kind, name, tmp_path / "home", out, out / "src", seconds)
        return ran, out

    return draw


def mapped(ran, name):
    """{paragraph text: pages it is printed on} as the map says, for paragraphs that hold text."""
    assert isinstance(ran.made, Produced), (ran.made, ran.log)
    pages, marks = typst_parse.parse(typst_parse.decode(ran.made.lines.encode()))
    assert pages == ran.made.pages
    texts = ran.made.sources[name]
    out: dict[str, set[int]] = {text: set() for text in texts if text.strip()}
    for mark in marks:
        out[texts[mark.line - 1]].add(mark.page)
    return out


def printed(folder, texts):
    """{text: pages of document.pdf that hold it}, as Poppler reads the pages people see."""
    in_image(folder, "pdftotext", "-layout", "document.pdf", "document.txt")
    pages = (folder / "document.txt").read_text(encoding="utf-8").split("\f")
    assert len(pages) > 2, "one page tells nothing about where a text is"
    solid = ["".join(page.split()) for page in pages]
    return {text: {n for n, page in enumerate(solid, 1) if "".join(text.split()) in page} for text in texts}


LINES = ["%03d번째 문단은 이 문서에서 한 번만 나오는 글이다." % n for n in range(1, 81)]
REST = {"표가 뒤에 온다", "왼쪽 칸", "오른쪽 칸", "둘째 글", "각주가 달린 글", "각주 글"}
OUTLINE = [
    *LINES,
    Para(("표가 ", "뒤에 온다"), (Table([[["왼쪽 칸"], ["오른쪽 칸", "둘째 글"]]]),)),
    Para(("각주가 달린 글",), (Footnote(["각주 글"]),)),
]


@pytest.fixture(scope="module")
def written(docker_reached, tmp_path_factory):
    """OUTLINE as {suffix: file}: the .hwpx of the helper, and the .hwp that rhwp makes of it."""
    folder = tmp_path_factory.mktemp("written")
    (folder / "out.hwpx").write_bytes(hwpx(OUTLINE))
    in_image(folder, "rhwp", "convert", "out.hwpx", "out.hwp")
    return {suffix: (folder / ("out." + suffix)).read_bytes() for suffix in ("hwp", "hwpx")}


@needs_docker
@pytest.mark.parametrize("suffix", ["hwp", "hwpx"])
def test_every_paragraph_of_a_real_hwp_document_is_found_where_it_is_printed(drawn, written, suffix):
    """rhwp and Limn's reader agree in both formats: body, cells and notes are found, each on its page."""
    ran, out = drawn("hwp", "a." + suffix, written[suffix])
    found = mapped(ran, "a." + suffix)
    assert set(found) == {*LINES, *REST}
    assert found == printed(out, found)


@needs_docker
def test_a_second_build_takes_unchanged_pages_from_the_first(drawn, written):
    """Drawing is what takes the time, so the same page is not drawn twice; the result is the same document."""
    raw = written["hwp"]
    first, one = drawn("hwp", "a.hwp", raw)
    kept = one.parent / "home" / "drawn"
    before = {path.name: path.read_bytes() for path in kept.rglob("*.pdf")}
    assert len(before) == first.made.pages
    for path in kept.rglob("*.pdf"):
        path.write_bytes(path.read_bytes() + b"\n%% kept\n")
    second, _ = drawn("hwp", "a.hwp", raw)
    assert second.made == first.made
    assert all(path.read_bytes().endswith(b"%% kept\n") for path in kept.rglob("*.pdf"))


@needs_docker
def test_every_paragraph_of_a_real_word_document_is_found_where_it_is_printed(drawn):
    """LibreOffice prints the marked copy, and the colours lead back to body, cells and notes."""
    ran, out = drawn("word", "a.docx", docx(*OUTLINE))
    found = mapped(ran, "a.docx")
    assert set(found) == {*LINES, *REST}
    assert found == printed(out, found)


@needs_docker
def test_text_behind_controls_that_print_the_title_is_found_where_it_is_printed(drawn):
    """The file keeps a short text in the controls and a title of many lines elsewhere, as a form filled in by a program
    does. LibreOffice prints the title: in a paragraph, round one, round a table, in another control and in the header."""
    package_ns = "http://schemas.openxmlformats.org/package/2006"
    prefixes = "xmlns:c='%s/metadata/core-properties' xmlns:d='http://purl.org/dc/elements/1.1/'" % package_ns
    bound = (
        '<w:sdt><w:sdtPr><w:dataBinding w:prefixMappings="%s" w:xpath="/c:coreProperties[1]/d:title[1]"'
        ' w:storeItemID="{6C3C8BC8-F283-45AE-878A-BAB7291924A1}"/><w:text/></w:sdtPr>' % prefixes
    ) + "<w:sdtContent>%s</w:sdtContent></w:sdt>"
    run, para = "<w:r><w:t>%s</w:t></w:r>", "<w:p>%s</w:p>"
    plain, table = "<w:sdt><w:sdtContent>%s</w:sdtContent></w:sdt>", "<w:tbl><w:tr><w:tc>%s</w:tc></w:tr></w:tbl>"
    kept = [run % ("담긴 글 %d" % n) for n in range(4)]
    body = [
        para % (bound % kept[0]),
        bound % (para % kept[1]),
        bound % (table % (para % kept[2])),
        plain % (para % (bound % (plain % kept[3]))),
        *(para % (run % line) for line in LINES),
    ]
    names = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    office_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    head = '<w:sectPr><w:headerReference xmlns:r="%s" w:type="default" r:id="r9"/></w:sectPr>' % office_ns
    relations = '<Relationships xmlns="%s/relationships">%%s</Relationships>' % package_ns
    relation = '<Relationship Id="%s" Type="%s" Target="%s"/>'
    parts: dict[str, str | bytes] = {
        "word/document.xml": "<w:document %s><w:body>%s</w:body></w:document>" % (names, "".join(body) + head),
        "word/header1.xml": "<w:hdr %s>%s</w:hdr>" % (names, para % (bound % (run % "머리"))),
        "word/_rels/document.xml.rels": relations % (relation % ("r9", office_ns + "/header", "header1.xml")),
        "docProps/core.xml": '<c:coreProperties xmlns:c="%s/metadata/core-properties" xmlns:d="http://purl.org/dc/'
        'elements/1.1/"><d:title>%s</d:title></c:coreProperties>' % (package_ns, "문서 제목의 긴 말 " * 20),
        "_rels/.rels": relations
        % (
            relation % ("r1", office_ns + "/officeDocument", "word/document.xml")
            + relation % ("r2", package_ns + "/relationships/metadata/core-properties", "docProps/core.xml")
        ),
    }
    ran, out = drawn("word", "a.docx", docx("x", extra=parts))
    found = mapped(ran, "a.docx")
    seen = printed(out, [*LINES, "담긴 글"])
    assert seen.pop("담긴 글") == set(), "LibreOffice printed the text in the controls and not the title"
    assert {text: found[text] for text in LINES} == seen
    assert all(found["담긴 글 %d" % n] for n in range(4))


def word_body(paragraphs):
    """A .docx whose body is these paragraphs of Word's XML, with one list."""
    names = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    level = '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="lowerRoman"/><w:lvlText w:val="%1."/>'
    level += '<w:pPr><w:ind w:left="2160" w:hanging="360"/></w:pPr></w:lvl>'
    listed = '<w:abstractNum w:abstractNumId="1">%s</w:abstractNum>' % level
    listed += '<w:num w:numId="1"><w:abstractNumId w:val="1"/></w:num>'
    relation = '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/%s"'
    relations = "http://schemas.openxmlformats.org/package/2006/relationships"
    parts: dict[str, str | bytes] = {
        "word/document.xml": "<w:document %s><w:body>%s</w:body></w:document>" % (names, "".join(paragraphs)),
        "word/numbering.xml": "<w:numbering %s>%s</w:numbering>" % (names, listed),
        "word/_rels/document.xml.rels": '<Relationships xmlns="%s">%s</Relationships>'
        % (relations, relation % "numbering" + ' Target="numbering.xml"/>'),
    }
    return docx("x", extra=parts)


def plain_run(text):
    """A run of Word's XML without a look of its own."""
    return "<w:r><w:t>%s</w:t></w:r>" % text


@needs_docker
def test_text_whose_look_a_tracked_change_altered_is_found_where_it_is_printed(drawn):
    """LibreOffice prints it bold in the colour of the author. It has to be bold in the marked copy too: every fourth
    paragraph here fills its lines to the end, and one that took a line less would move all that follows."""
    who = 'w:id="1" w:author="A" w:date="2026-01-01T00:00:00Z"'
    run = "<w:r>%s<w:t>%s</w:t></w:r>"
    was = "<w:rPr><w:rPrChange %s><w:rPr><w:i/></w:rPr></w:rPrChange></w:rPr>" % who
    former = "<w:pPr><w:pPrChange %s><w:pPr><w:ind w:left='90'/></w:pPr></w:pPrChange></w:pPr>" % who
    ways = [
        lambda text: "<w:p>%s</w:p>" % run % (was, text),
        lambda text: "<w:p>%s%s</w:p>" % (former, run % ("", text)),
        lambda text: "<w:p>%s<w:ins %s>%s</w:ins></w:p>" % (former, who, run % (was, text)),
        lambda text: "<w:p>%s</w:p>" % run % (was, text + " wide words of a line" * 20),
    ]
    ran, out = drawn("word", "a.docx", word_body(ways[n % 4](line) for n, line in enumerate(LINES)))
    found = mapped(ran, "a.docx")
    seen = printed(out, LINES)
    pages = {line: next(on for text, on in found.items() if text.startswith(line)) for line in LINES}
    assert {line for line in LINES if not seen[line] or not seen[line] <= pages[line]} == set()


@needs_docker
def test_text_behind_a_list_of_links_in_narrow_cells_is_found_where_it_is_printed(drawn):
    """A list item begins with a link, in a cell with no room behind the number. Under a name LibreOffice does not know,
    the field took a line for its number and one for its text, and all that follows lay lower than on the page."""
    mark = '<w:r><w:fldChar w:fldCharType="%s"/></w:r>'
    link = mark % "begin" + '<w:r><w:instrText>HYPERLINK "https://example.com"</w:instrText></w:r>'
    link += mark % "separate" + "<w:r><w:t>table of </w:t></w:r>" + mark % "end"
    numbered = '<w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
    cell = '<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/></w:tcPr><w:p>%s</w:p></w:tc>'
    rows = ["<w:tr>%s%s</w:tr>" % (cell % (1500, numbered + link), cell % (6000, plain_run(n))) for n in LINES]
    grid = '<w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr><w:tblGrid><w:gridCol w:w="1500"/><w:gridCol w:w="6000"/></w:tblGrid>'
    ran, out = drawn("word", "a.docx", word_body(["<w:tbl>%s%s</w:tbl><w:p/>" % (grid, "".join(rows))]))
    found = mapped(ran, "a.docx")
    assert {line: found[line] for line in LINES} == printed(out, LINES)


@needs_docker
def test_text_behind_a_control_that_was_deleted_is_found_where_it_is_printed(drawn):
    """Word says so of the control and prints the text as it is. LibreOffice printed all that follows as deleted, in the
    colour of the author."""
    ranges = '<w:customXmlDelRange%s w:id="%d" w:author="A" w:date="2026-01-01T00:00:00Z"/>'
    control = "%s<w:sdt><w:sdtContent>%s%s%s</w:sdtContent></w:sdt>%s" % (
        ranges % ("Start", 1),
        ranges % ("End", 1),
        plain_run("word "),
        ranges % ("Start", 2),
        ranges % ("End", 2),
    )
    ran, out = drawn("word", "a.docx", word_body("<w:p>%s%s</w:p>" % (control, plain_run(line)) for line in LINES))
    found = mapped(ran, "a.docx")
    assert {line: found["word " + line] for line in LINES} == printed(out, LINES)


@needs_docker
@pytest.mark.parametrize("way", ["btLr", "tbRl"])
def test_text_that_is_turned_in_a_cell_is_found_where_it_is_printed(drawn, way):
    """pdftohtml gives turned text no width, so the lines of a turned cell had no place. The marks stand beside each
    other in reading order, one for each line, and none reaches into the cell beside it."""
    turn = '<w:tcPr><w:tcW w:w="3000" w:type="dxa"/><w:textDirection w:val="%s"/></w:tcPr>' % way
    names = ["Outer face", "Inner face", "Heat flow of the whole wall and of all its layers"]
    cells = "<w:tc>%s%s</w:tc>" % (turn, "".join("<w:p>%s</w:p>" % plain_run(name) for name in names))
    cells += '<w:tc><w:tcPr><w:tcW w:w="3000" w:type="dxa"/></w:tcPr><w:p>%s</w:p></w:tc>' % plain_run("beside")
    row = '<w:tr><w:trPr><w:trHeight w:val="2400" w:hRule="exact"/></w:trPr>%s</w:tr>' % cells
    grid = '<w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="3000"/></w:tblGrid>'
    ran, _ = drawn("word", "a.docx", word_body(["<w:tbl>%s%s</w:tbl><w:p/>" % (grid, row)]))
    assert isinstance(ran.made, Produced), ran.log
    _, marks = typst_parse.parse(typst_parse.decode(ran.made.lines.encode()))
    rects = {n: [mark.rect for mark in marks if mark.line == n] for n in (1, 2, 3, 4)}
    assert len(rects[1]) == len(rects[2]) == len(rects[4]) == 1 <= len(rects[3])
    lines = rects[1] + rects[2] + rects[3]
    lefts = [x for x, _, _, _ in lines]
    assert lefts == sorted(lefts, reverse=way == "tbRl")
    assert all(tall > wide for _, _, wide, tall in rects[1] + rects[2])
    assert max(x + wide for x, _, wide, _ in lines) < rects[4][0][0]


@needs_docker
def test_a_field_written_as_one_element_is_found_where_it_is_printed(drawn):
    """LibreOffice works the number of a caption out and prints it in the colour of the field, not of the words Word
    left in it."""
    field = '<w:p><w:fldSimple w:instr=" SEQ Table \\* ARABIC ">%s</w:fldSimple></w:p>'
    numbers = [str(n) for n in range(1, 81)]
    ran, _ = drawn("word", "a.docx", word_body(field % plain_run(n) for n in numbers))
    found = mapped(ran, "a.docx")
    assert [number for number, pages in found.items() if len(pages) != 1] == []
    assert set().union(*found.values()) == set(range(1, ran.made.pages + 1))


@needs_docker
def test_a_link_beside_text_in_its_style_is_printed_in_the_colour_of_its_paragraph(docker_reached, tmp_path):
    """Word leaves the full stop behind a link in the link's style. Every way to write a link is found all the same."""
    look = '<w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>'
    text, mark = "<w:r>%s<w:t>%s</w:t></w:r>", '<w:r><w:fldChar w:fldCharType="%s"/></w:r>'
    shown, target = text % (look, "링크"), 'HYPERLINK "https://example.com"'
    ways = [
        '<w:hyperlink r:id="r9">%s</w:hyperlink>' % shown,
        '<w:hyperlink w:anchor="a">%s</w:hyperlink>' % shown,
        "<w:fldSimple w:instr='%s'>%s</w:fldSimple>" % (target, shown),
        "".join((mark % "begin", "<w:r><w:instrText>%s</w:instrText></w:r>" % target, mark % "separate", shown))
        + mark % "end",
    ]
    body = "".join("<w:p>%s%s%s</w:p>" % (text % ("", "앞"), way, text % (look, "끝")) for way in ways)
    office_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    relation = '<Relationship Id="%s" Type="' + office_ns + '/%s" Target="%s"/>'
    link = relation % ("r9", "hyperlink", "https://example.com")
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    parts: dict[str, str | bytes] = {
        "word/document.xml": '<w:document xmlns:w="%s" xmlns:r="%s"><w:body>%s</w:body></w:document>'
        % (w, office_ns, body),
        "word/styles.xml": '<w:styles xmlns:w="%s"><w:style w:type="character" w:styleId="Hyperlink"><w:name '
        'w:val="Hyperlink"/><w:rPr><w:color w:val="1A4480"/></w:rPr></w:style></w:styles>' % w,
        "word/_rels/document.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
        'relationships">%s</Relationships>'
        % (link.replace('"/>', '" TargetMode="External"/>') + relation % ("r1", "styles", "styles.xml")),
    }
    raw = docx("x", extra=parts)
    (tmp_path / "marked.docx").write_bytes(marked_copy(raw))
    in_image(
        tmp_path, "soffice", "-env:UserInstallation=file:///tmp/p", "--headless", "--convert-to", "pdf", "marked.docx"
    )
    in_image(tmp_path, "pdftohtml", "-xml", "-i", "-q", "-noroundcoord", "marked.pdf", "marked")
    _, pieces = coloured_pieces((tmp_path / "marked.xml").read_bytes())
    said = {n: "".join(piece.printed.text for piece in pieces if piece.number == n).split() for n in range(5)}
    assert said == {0: [], **{n: ["앞링크끝"] for n in range(1, 5)}}


@needs_docker
def test_a_damaged_document_fails_with_what_the_tool_said(drawn):
    """Limn's reader takes the file and rhwp does not: the build fails and nothing is published."""
    ran, _ = drawn("hwp", "a.hwp", hwp(["하나"]))  # no style tables, which rhwp needs
    assert isinstance(ran.made, CompilerFailed)


@needs_docker
def test_a_run_that_takes_too_long_ends_and_leaves_no_container(docker_reached, tmp_path):
    """A document can keep a program busy for ever; the container goes with the run that gave up on it."""
    docker = Docker("docker")
    script = tmp_path / "long.sh"
    script.write_text("echo started; sleep 300\n")
    status, said, late = office.InContainer(docker, IMAGE, "").run(script, [], tmp_path, 3)
    assert status != 0 and late and said.startswith("started\n")
    assert docker.ask("ps", "-aq", "--filter", "name=limn-office-", "--filter", "volume=%s" % tmp_path) == ""


@needs_docker
def test_a_container_ends_with_a_limn_that_was_killed(docker_reached, tmp_path):
    """Nobody is left to remove it, and killing docker's client does not end what the container runs."""
    script = tmp_path / "long.sh"
    script.write_text("echo started > /work/started; sleep 300\n")
    code = (
        "import sys\nfrom pathlib import Path\nfrom limn.builds import office_container_service as office\n"
        "from limn.builds.tex_container_service import Docker\n"
        "folder = Path(sys.argv[1])\n"
        "office.InContainer(Docker('docker'), sys.argv[2], '').run(folder / 'long.sh', [], folder, 300)\n"
    )
    limn = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), IMAGE])
    deadline = time.monotonic() + 60
    while not (tmp_path / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    limn.kill()
    limn.wait()
    assert (tmp_path / "started").exists()
    left = ["ps", "-aq", "--filter", "volume=%s" % tmp_path]
    deadline = time.monotonic() + 20
    while (seen := Docker("docker").ask(*left)) and time.monotonic() < deadline:
        time.sleep(0.2)
    if seen:
        Docker("docker").ask("rm", "--force", seen)
    assert seen == ""


@needs_docker
@pytest.mark.parametrize("status", [0, 7])
def test_a_container_answers_with_the_scripts_status_and_output(docker_reached, tmp_path, status):
    """What waits for Limn's end inside the container neither holds up the answer nor changes it."""
    script = tmp_path / "say.sh"
    script.write_text('cat; printf "%%s|" "$@"; exit %d\n' % status)
    began = time.monotonic()
    done = office.InContainer(Docker("docker"), IMAGE, "").run(script, ["word", office.FOLDER], tmp_path, 60)
    assert done == (status, "word|/work|", False)
    assert time.monotonic() - began < 30
