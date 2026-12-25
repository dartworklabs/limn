"""limn.builds.office_build_service - from a HWP or Word file to the pages and the line map a build publishes.

The tools stand in as an object that writes what make.sh leaves; test_office_container.py runs the real ones.

Run: uv run pytest -q src/limn/builds/tests/test_office_build.py
"""

import hashlib
import json
import os
import subprocess
import unittest.mock
from pathlib import Path

import pytest

from limn.builds import office_build_service as service, typst_parse
from limn.builds.compiler_run import CompilerFailed, CompilerLate, Produced
from limn.builds.office_container_service import InContainer, NoOfficeTools, OnHost
from limn.builds.values import BuildFailed, BuildOk, BuildSkipped
from limn.platform.docx_colours import colour_of
from limn.runtime.documents import Doc

from helpers import Base, minimal_pdf, needs_tex, ps, req, split_resp
from helpers_office import docx, hwp


class Tools(OnHost):
    """The drawing tools, which leave the files given to them and remember what they were asked."""

    def __init__(self, files, answer=(0, "그렸다", False), name="tools 1"):
        """files are written into the work folder on a run that answers `answer`."""
        self.__dict__.update(files=files, answer=answer, name=name, runs=[], seen=[])

    def names(self):
        """The tools' version."""
        return self.name

    def run(self, script, arguments, folder, seconds):
        """Note the call and what lay in the folder, and leave the files."""
        self.runs.append((script, list(arguments), seconds))
        self.seen.append({str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()})
        for name, raw in self.files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(raw)
        return self.answer


BOX = {"x": 0, "y": 0, "w": 100, "h": 100}


def layout(*lines):
    """A page of rhwp's layout whose lines are (paragraph, text)."""
    runs = [
        {"type": "TextLine", "pi": pi, "bbox": BOX, "children": [{"type": "TextRun", "bbox": BOX, "text": text}]}
        for pi, text in lines
    ]
    return json.dumps({"type": "Page", "bbox": BOX, "children": runs}).encode()


def hwp_files(*pages, pdf=b"%PDF-1.7 pages"):
    """What make.sh leaves for a HWP document of one section."""
    files = {"tree/%04d.json" % n: raw for n, raw in enumerate(pages)}
    files |= {"pages/%064x.pdf" % n: b"%%PDF-page %d" % n for n in range(len(pages))}
    return {**files, "layout.json": json.dumps({"pages": [{"section": 0}] * len(pages)}).encode(), "document.pdf": pdf}


MARKED = (
    b'<page number="1" position="absolute" top="0" left="0" height="1000" width="800">'
    b'<fontspec id="0" size="10" family="x" color="#%06x"/>'
    b'<text top="100" left="80" width="100" height="20" font="0">\xeb\x91\x98</text></page>'
) % colour_of(2)
WORD_FILES = {"document.pdf": b"%PDF-1.7 clean", "clean.xml": MARKED, "marked.xml": MARKED}


NO_IMAGE = NoOfficeTools("이미지가 없습니다")


def host_failed(why):
    """The failure of the tools on PATH, on a machine without the image: why, and what may help."""
    return CompilerFailed("%s\n%s" % (why, service.TRY_IMAGE))


class Image(Tools, InContainer):
    """The tools of the image, which leave the files given to them."""


@pytest.fixture
def draw(tmp_path, monkeypatch):
    """Draw a document with the given tools as one build does; each call is a build of its own in the same home."""

    def run(tools, raw, name="a.hwp", kind="hwp", fonts=None, image=NO_IMAGE):
        """The CompilerRun of the document `raw`, on a machine with these tools and this image."""
        number = len(list(tmp_path.glob("build*")))
        out = tmp_path / ("build%d" % number)
        copy = out / "src" / name
        copy.parent.mkdir(parents=True)
        copy.write_bytes(raw)
        for font, data in (fonts or {}).items():
            (copy.parent / "fonts").mkdir(exist_ok=True)
            (copy.parent / "fonts" / font).write_bytes(data)
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        monkeypatch.setattr(service, "find_tools", lambda asked: tools if asked == kind else None)
        monkeypatch.setattr(service, "image_tools", lambda: image)
        return service.draw_office(kind, name, home, out, out / "src", 60)

    return run


def marks(made):
    """(file, paragraph, page) of every mark of a finished drawing."""
    assert isinstance(made, Produced), made
    count, found = typst_parse.parse(json.loads(made.lines))
    assert count == made.pages
    return [(mark.file, mark.line, mark.page) for mark in found]


def test_a_hwp_document_becomes_pages_a_map_and_its_paragraphs(draw, tmp_path):
    """The published text is what Limn's own reader found, one paragraph a line, and the name is the manuscript's."""
    tools = Tools(hwp_files(layout((0, "하나")), layout((1, "둘"))))
    ran = draw(tools, hwp(["하나", "둘"]), "글/a.hwp")
    assert marks(ran.made) == [("글/a.hwp", 1, 1), ("글/a.hwp", 2, 2)]
    assert ran.made.sources == {"글/a.hwp": ["하나", "둘"]}
    assert ran.made.reads == {"글/a.hwp"}
    assert (tmp_path / "build0" / "document.pdf").read_bytes() == b"%PDF-1.7 pages"
    assert ran.log == "그렸다"
    assert [(arguments, seconds) for _, arguments, seconds in tools.runs] == [(["hwp", "{folder}", "60"], 70)]


def test_a_word_document_is_drawn_twice_and_its_clean_copy_is_shown(draw, tmp_path):
    """The marked copy holds the paragraph numbers as colours; the clean one is the author's file, byte for byte."""
    tools = Tools(WORD_FILES)
    raw = docx("하나", "둘")
    ran = draw(tools, raw, "a.docx", "word")
    assert marks(ran.made) == [("a.docx", 2, 1)]
    assert (tmp_path / "build0" / "document.pdf").read_bytes() == b"%PDF-1.7 clean"
    given = tools.seen[0]
    assert given["clean.docx"] == raw
    assert given["marked.docx"] != raw


def test_a_word_document_whose_copies_print_its_lines_at_other_places_is_not_published(draw):
    """People see the clean copy, so what the marked one says of a line that lies elsewhere would be a wrong pin."""
    head, line, tail = MARKED.partition(b"<text")[0], MARKED[MARKED.index(b"<text") : -7], b"</page>"
    marked = head + b"".join(line.replace(b'top="100"', b'top="%d"' % (100 + 20 * n)) for n in range(6)) + tail
    moved = head + b"".join(line.replace(b'top="100"', b'top="%d"' % (300 + 20 * n)) for n in range(6)) + tail
    raw = docx("하나", "둘")
    made = draw(Tools({**WORD_FILES, "clean.xml": marked, "marked.xml": marked}), raw, "a.docx", "word").made
    assert len(marks(made)) == 6
    made = draw(Tools({**WORD_FILES, "clean.xml": moved, "marked.xml": marked}), raw, "a.docx", "word").made
    assert made == host_failed(service.MISFIT % (6, 6))


def test_fonts_beside_the_document_go_along_and_count_as_read(draw):
    """A changed font must draw the document again, so the build names it among its files."""
    tools = Tools(WORD_FILES)
    ran = draw(tools, docx("하나", "둘"), "글/a.docx", "word", fonts={"나눔.ttf": b"font"})
    assert tools.seen[0]["fonts/나눔.ttf"] == b"font"
    assert ran.made.reads == {"글/a.docx", "글/fonts/나눔.ttf"}


def test_the_drawn_pages_of_a_build_are_offered_to_the_next_one_with_the_same_tools_and_fonts(draw):
    """A page's digest does not tell which rhwp or font drew it, so another set of either starts from nothing."""
    raw = hwp(["하나"])
    files = hwp_files(layout((0, "하나")))

    def offered(tools, fonts=None):
        """The page PDFs the run found in have/."""
        draw(tools, raw, fonts=fonts)
        return sorted(name for name in tools.seen[0] if name.startswith("have/"))

    page = "have/%064x.pdf" % 0
    assert offered(Tools(files)) == []
    assert offered(Tools(files)) == [page]
    assert offered(Tools(files, name="tools 2")) == []
    assert offered(Tools(files, name="tools 2")) == [page]
    assert offered(Tools(files, name="tools 2"), {"a.ttf": b"1"}) == []
    assert offered(Tools(files, name="tools 2"), {"a.ttf": b"2"}) == []
    assert offered(Tools(files, name="tools 2"), {"a.ttf": b"2"}) == [page]
    assert offered(Tools(files, name="tools 2"), {"b.ttf": b"2"}) == []


def test_only_the_last_builds_pages_are_kept(draw, tmp_path):
    """The folder never grows with the number of builds."""
    draw(Tools(hwp_files(layout((0, "하나")), layout((0, "하나")))), hwp(["하나"]))
    draw(Tools(hwp_files(layout((0, "하나")))), hwp(["하나"]))
    kept = [p for p in (tmp_path / "home").rglob("*") if p.is_file()]
    assert [p.name for p in kept] == ["%064x.pdf" % 0]


@pytest.mark.parametrize(
    ("answer", "made"),
    [
        ((None, "…", True), CompilerLate()),
        ((124, "…", False), CompilerLate()),  # the script's own limit
        ((1, "rhwp: 오류", False), host_failed("exit 1")),
    ],
)
def test_a_run_that_fails_or_takes_too_long_says_so_and_keeps_its_output(draw, answer, made):
    """The reader of the build log sees what the tool printed."""
    ran = draw(Tools(hwp_files(layout((0, "하나"))), answer), hwp(["하나"]))
    assert (ran.made, ran.log) == (made, answer[1])


@pytest.mark.parametrize("missing", ["document.pdf", "layout.json"])
def test_a_file_the_tools_did_not_leave_fails_the_build(draw, missing):
    """Success in name only is a failure."""
    files = hwp_files(layout((0, "하나")))
    del files[missing]
    assert isinstance(draw(Tools(files), hwp(["하나"])).made, CompilerFailed)


def test_a_pdf_that_is_none_fails_the_build(draw):
    """An error page of a tool is not published as the document."""
    made = draw(Tools(hwp_files(layout((0, "하나")), pdf=b"error")), hwp(["하나"])).made
    assert made == host_failed("no PDF, or one that is too large")


def test_pages_and_layouts_that_do_not_agree_fail_the_build(draw):
    """The layouts are matched with the pages by order alone, so a missing one would shift all after it."""
    files = hwp_files(layout((0, "하나")), layout((0, "하나")))
    del files["tree/0000.json"]
    assert draw(Tools(files), hwp(["하나"])).made == host_failed("rhwp gave 2 pages and 1 layouts")


def test_a_document_whose_lines_mostly_have_no_paragraph_is_not_published(draw):
    """Pins on a document the two programs read differently would land wrong: the build says why instead."""
    lines = [(0, "다른 글 %d" % n) for n in range(6)]
    made = draw(Tools(hwp_files(layout((0, "하나"), *lines))), hwp(["하나"])).made
    assert made == host_failed(service.MISFIT % (7, 6))
    made = draw(Image(hwp_files(layout((0, "하나"), *lines))), hwp(["하나"])).made
    assert made == CompilerFailed(service.MISFIT % (7, 6))


def test_what_the_machines_own_tools_cannot_draw_is_drawn_with_the_image(draw, tmp_path):
    """An older LibreOffice lays some documents out so that their lines are not found, and Limn's image does not. Its
    drawing takes the first one's place, in the time that is left, and nothing of the first is taken along."""
    lines = [(0, "다른 글 %d" % n) for n in range(6)]
    misfit = {**hwp_files(layout((0, "하나"), *lines)), "tree/0001.json": b"{}"}
    for first in (Tools(misfit), Tools(hwp_files(layout(*lines))), Tools({}, (1, "실패", False)), Tools({})):
        image = Image(hwp_files(layout((0, "하나")), pdf=b"%PDF-1.7 image"), (0, "이미지로 그렸다", False))
        ran = draw(first, hwp(["하나"]), image=image)
        assert marks(ran.made) == [("a.hwp", 1, 1)]
        assert ran.log == "이미지로 그렸다"
        assert sorted(tmp_path.glob("build*/document.pdf"))[-1].read_bytes() == b"%PDF-1.7 image"
        assert [len(first.runs), len(image.runs)] == [1, 1]
        assert 0 < image.runs[0][2] <= 70
        assert {name for name in image.seen[0] if not name.startswith("have/")} == {"document.hwp"}


def test_the_image_is_not_asked_when_the_first_drawing_is_good_or_late(draw):
    """A document that is drawn needs no second drawing, and one that took all the time has none left for it."""
    image = Image(hwp_files(layout((0, "하나"))))
    assert isinstance(draw(Tools(hwp_files(layout((0, "하나")))), hwp(["하나"]), image=image).made, Produced)
    assert draw(Tools({}, (None, "", True)), hwp(["하나"]), image=image).made == CompilerLate()
    assert image.runs == []


@pytest.mark.parametrize(
    ("raw", "why"), [(hwp(["하나"], flags=3), "password"), (b"not a document", "")], ids=["password", "damaged"]
)
def test_a_document_that_cannot_be_read_fails_before_any_tool_runs(draw, raw, why):
    """The person reads the reason: a password was set since the server started, or the file is damaged."""
    tools = Tools({})
    made = draw(tools, raw).made
    assert isinstance(made, CompilerFailed) and why in made.why and made.why
    assert tools.runs == []


def test_without_tools_the_build_says_what_to_do(draw):
    """The advice is the failure's reason, so the viewer shows it."""
    assert draw(NoOfficeTools("`limn para setup`을 실행하세요"), hwp(["하나"])).made == CompilerFailed(
        "`limn para setup`을 실행하세요"
    )


def test_the_layouts_are_read_in_the_order_of_their_page_numbers(draw):
    """rhwp writes three digits, and more from page 1000 on, which a listing puts elsewhere."""
    files = hwp_files(layout((0, "하나")), layout((1, "둘")), layout((2, "셋")))
    for number, name in enumerate(("101", "999", "1000")):
        files["tree/a_%s.json" % name] = files.pop("tree/%04d.json" % number)
    assert marks(draw(Tools(files), hwp(["하나", "둘", "셋"])).made) == [
        ("a.hwp", 1, 1),
        ("a.hwp", 2, 2),
        ("a.hwp", 3, 3),
    ]


FAKE_RHWP = """#!/bin/sh
case $1 in
export-svg) for n in %s; do echo "drawing $n" > "svg/document_$n.svg"; done;;
dump-pages) echo '{}';;
export-pdf) echo "page $4" > "$6";;
esac
"""


def test_the_pages_are_drawn_and_joined_in_the_order_of_their_numbers(tmp_path):
    """The script puts page 1000 behind page 999, and takes a page drawn before from where it lies."""
    tools, work = tmp_path / "bin", tmp_path / "work"
    tools.mkdir()
    work.mkdir()
    for name, text in (("rhwp", FAKE_RHWP % "101 999 1000"), ("pdfunite", "#!/bin/sh\ncat $1 $2 $3 > $4\n")):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    env = {**os.environ, "PATH": "%s:%s" % (tools, os.environ["PATH"])}
    script = Path(service.__file__).parent / "office_image" / "make.sh"
    subprocess.run(["sh", script, "hwp", work, "60"], env=env, check=True, timeout=60)
    assert (work / "document.pdf").read_text() == "page 0\npage 1\npage 2\n"
    kept = {
        name: (work / "pages" / ("%s.pdf" % hashlib.sha256(b"drawing %s\n" % name).hexdigest())).read_text()
        for name in (b"101", b"999", b"1000")
    }
    assert kept == {b"101": "page 0\n", b"999": "page 1\n", b"1000": "page 2\n"}  # the next build takes them by drawing


CROWDED_RHWP = """#!/bin/sh
case $1 in
export-svg) for n in $(seq 100 139); do echo "drawing $n" > "svg/document_$n.svg"; done;;
dump-pages) echo '{}';;
export-pdf)
    mkdir -p busy
    : > "busy/$4"
    tries=0
    while [ ! -e full ] && [ $tries -lt 200 ]; do
        [ "$(ls busy | wc -l)" -lt %d ] || : > full
        sleep 0.02
        tries=$((tries + 1))
    done
    ls busy | wc -l >> counts
    sleep 0.05
    rm "busy/$4"
    echo "page $4" > "$6";;
esac
"""


@pytest.mark.parametrize(("cores", "together"), [("undefined", 6), ("2", 6), ("20", 10), ("64", 16)])
def test_as_many_pages_are_drawn_together_as_half_the_cores(tmp_path, cores, together):
    """rhwp reads the whole document for each page: 219 pages took two minutes, six at a time, on a machine of 64 cores."""
    tools, work = tmp_path / "bin", tmp_path / "work"
    tools.mkdir()
    work.mkdir()
    for name, text in (
        ("rhwp", CROWDED_RHWP.replace("%d", str(together))),
        ("getconf", "#!/bin/sh\necho %s\n" % cores),
        ("pdfunite", "#!/bin/sh\nfor last; do :; done\n: > $last\n"),
    ):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    env = {**os.environ, "PATH": "%s:%s" % (tools, os.environ["PATH"])}
    script = Path(service.__file__).parent / "office_image" / "make.sh"
    subprocess.run(["sh", script, "hwp", work, "60"], env=env, check=True, timeout=60)
    assert (work / "full").exists()
    assert max(int(count) for count in (work / "counts").read_text().split()) == together


def test_a_link_in_place_of_the_pages_is_not_kept(draw, tmp_path):
    """The next build would copy what it leads to into the folder the tools see."""
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / ("%064x.pdf" % 5)).write_bytes(b"secret")

    class Linking(Tools):
        """Tools that leave a link where the drawn pages belong."""

        def run(self, script, arguments, folder: Path, seconds):
            """Leave the files, then put the link in the place of the pages."""
            done = super().run(script, arguments, folder, seconds)
            (folder / "pages").rename(folder / "moved")
            (folder / "pages").symlink_to(secret)
            return done

    files = hwp_files(layout((0, "하나")))
    draw(Linking(files), hwp(["하나"]))
    after = Tools(files)
    draw(after, hwp(["하나"]))
    assert [name for name in after.seen[0] if name.startswith("have/")] == []


def test_a_link_a_tool_left_is_not_followed(draw, tmp_path, monkeypatch):
    """The tools read an untrusted document: what they leave is taken only as plain files of the work folder."""
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"%PDF-1.7 secret")

    class Linking(Tools):
        """Tools that leave a link where the PDF belongs."""

        def run(self, script, arguments, folder: Path, seconds):
            """Leave the files, then put the link in the PDF's place."""
            done = super().run(script, arguments, folder, seconds)
            (folder / "document.pdf").unlink()
            (folder / "document.pdf").symlink_to(secret)
            return done

    assert isinstance(draw(Linking(hwp_files(layout((0, "하나")))), hwp(["하나"])).made, CompilerFailed)


class Restarts(Base):
    """The server started again over the pages it published for a HWP document, drawn by tools that leave one page."""

    def start(self, folder):
        """Register folder/a.hwp under the key `rp` and start with --no-build; the build's result and the PDF shown."""
        root = self.src / folder
        doc = Doc("rp", "보고서", "hwp", root, root / "a.hwp", paths=ps.APP.C.paths)
        ps.APP.set_docs([doc])
        self.addCleanup(ps.APP.set_docs, None)
        tools = Tools(hwp_files(layout((0, "하나")), pdf=minimal_pdf(folder)))
        with unittest.mock.patch.object(service, "find_tools", lambda kind: tools):
            result = ps.APP.build_requests.init_doc(doc, no_build=True, wait=True)
        code, _, pdf = split_resp(self.talk(req("GET", "/pdf?doc=rp")))
        return result, pdf if code == 200 else None

    @needs_tex("pdftoppm", "pdfinfo")
    def test_a_restart_keeps_the_pages_of_the_same_file_and_of_no_other(self):
        """Nothing changed: nothing is drawn. An edit is drawn at startup. A file caught half-written keeps the last
        pages, and the same half in another folder is another document, whose reader never sees them."""
        for folder in ("first", "other"):
            (self.src / folder).mkdir()
            (self.src / folder / "a.hwp").write_bytes(hwp(["하나"]))
        result, pdf = self.start("first")
        self.assertIsInstance(result, BuildOk)
        self.assertEqual(pdf, minimal_pdf("first"))
        self.assertIsInstance(self.start("first")[0], BuildSkipped)
        (self.src / "first" / "a.hwp").write_bytes(hwp(["하나", "둘"]))
        self.assertIsInstance(self.start("first")[0], BuildOk)
        for folder in ("first", "other"):
            (self.src / folder / "a.hwp").write_bytes(hwp(["하나"])[:700])
        result, pdf = self.start("first")
        self.assertIsInstance(result, BuildFailed)
        self.assertEqual(pdf, minimal_pdf("first"))
        result, pdf = self.start("other")
        self.assertIsInstance(result, BuildFailed)
        self.assertIsNone(pdf)
