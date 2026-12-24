"""The build of a HWP or Word document: the copy, its paragraphs, the pages and the line map between them."""

import hashlib
import os
import re
import shutil
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from limn.builds.compiler_run import CompilerFailed, CompilerLate, CompilerRun, Produced
from limn.builds.office_container_service import (
    FOLDER,
    SCRIPT,
    InContainer,
    NoOfficeTools,
    OfficeKind,
    OnHost,
    find_tools,
)
from limn.builds.office_parse import MapResult, coloured_pieces, encode_map, map_hwp, map_word, page_sections
from limn.builds.typst_parse import MAP_LIMIT
from limn.platform.docx_marking import marked_copy
from limn.platform.files import read_below
from limn.platform.paragraph_parts import Paragraph
from limn.platform.paragraphs import read_paragraphs

OUTPUT_LIMIT = 64 * 1024 * 1024  # one file of layout a tool wrote
PDF_LIMIT = 256 * 1024 * 1024
PAGES_LIMIT = 20_000
FONTS = "fonts"  # the folder beside the document whose fonts are used first
KEPT_PAGES = "drawn"  # in the document's state folder: the PDF of each page of the last build, under its digest
MISFIT = "본문에서 문단을 찾지 못한 글줄이 너무 많습니다(%d줄 중 %d줄). 이 문서는 아직 지원하지 않습니다."


def draw_office(kind: OfficeKind, name: str, home: Path, out: Path, root: Path, seconds: int) -> CompilerRun:
    """Draw the document `name` of the snapshot in root with the tools the machine has now, and map its paragraphs
    (limn.builds.engine.MapCompiler): document.pdf is left in out. home is the document's state folder, which keeps the
    drawn pages for the next time."""
    try:
        match find_tools(kind):
            case NoOfficeTools(advice=advice):
                return CompilerRun("", CompilerFailed(advice))
            case (OnHost() | InContainer()) as tools:
                return _Drawing(kind, name, home, tools, out, root / name, seconds).run()
    except (OSError, ValueError, RecursionError) as error:  # ValueError: Unreadable among others
        return CompilerRun("", CompilerFailed(str(error)))


def page_order(name: str) -> tuple[int, str]:
    """What puts the files rhwp wrote for the pages (document_001.svg) in the order of the pages, as make.sh does."""
    digits = re.search(r"(\d+)\.\w+\Z", name, re.ASCII)
    return int(digits[1]) if digits else 0, name


def _files(folder: Path) -> list[Path]:
    """The files under a folder in order, none when it is not there."""
    return sorted(path for path in folder.rglob("*") if path.is_file())


class _Drawing:
    """One document being drawn in the build's temporary folder."""

    def __init__(
        self,
        kind: OfficeKind,
        name: str,
        home: Path,
        tools: OnHost | InContainer,
        out: Path,
        copy: Path,
        seconds: int,
    ) -> None:
        """Draw the file `copy`, whose name in the document is `name`; see draw_office for the rest."""
        self._kind: OfficeKind = kind
        self._name: str = name
        self._home: Path = home
        self._tools: OnHost | InContainer = tools
        self._out: Path = out
        self._copy: Path = copy
        self._work: Path = out / "work"
        self._seconds: int = seconds

    def run(self) -> CompilerRun:
        """Draw it: the log, and what is published."""
        raw = self._copy.read_bytes()
        paragraphs = read_paragraphs(self._name, raw)
        texts = [paragraph.text for paragraph in paragraphs]
        self._work.mkdir()
        reads = frozenset({self._name})
        if (fonts := self._copy.parent / FONTS).is_dir():
            shutil.copytree(fonts, self._work / FONTS)
            beside = PurePosixPath(self._name).parent
            reads |= {str(beside / FONTS / font.relative_to(fonts).as_posix()) for font in _files(fonts)}
        if self._kind == "hwp":
            shutil.copyfile(self._copy, self._work / "document.hwp")
            self._take_pages()
        else:
            shutil.copyfile(self._copy, self._work / "clean.docx")
            (self._work / "marked.docx").write_bytes(marked_copy(raw))
        status, log, late = self._tools.run(
            SCRIPT, [self._kind, FOLDER, str(self._seconds)], self._work, self._seconds + 10
        )
        log = log[-8000:]
        if late or status == 124:
            return CompilerRun(log, CompilerLate())
        if status != 0:
            return CompilerRun(log, CompilerFailed("exit %s" % status))
        pdf = read_below(self._work, "document.pdf", PDF_LIMIT)
        if not pdf or not pdf.startswith(b"%PDF-"):
            return CompilerRun(log, CompilerFailed("no PDF, or one that is too large"))
        os.replace(self._work / "document.pdf", self._out / "document.pdf")
        if self._kind == "hwp":
            pages, result = self._hwp_map(paragraphs)
            self._keep_pages()
        else:
            pages, result = self._word_map(paragraphs)
        if not result.fits:
            total = result.found + result.missed
            return CompilerRun(log, CompilerFailed(MISFIT % (total, result.missed)))
        lines = encode_map(result, pages)
        if len(lines.encode()) > MAP_LIMIT:
            raise ValueError("the document has too many printed lines")
        return CompilerRun(log, Produced(lines, {self._name: texts}, pages, reads))

    def _output(self, name: str) -> bytes:
        """A file a tool wrote. Raises ValueError when it is missing, a link or too large."""
        raw = read_below(self._work, name, OUTPUT_LIMIT)
        if raw is None:
            raise ValueError("%s is missing or too large" % name)
        return raw

    def _hwp_map(self, paragraphs: Sequence[Paragraph]) -> tuple[int, MapResult]:
        """The pages rhwp laid out and the map of their lines."""
        sections = page_sections(self._output("layout.json"))
        # rhwp numbers its files, and a number of four digits sorts before one of three
        found = [entry.name for entry in os.scandir(self._work / "tree") if entry.name.endswith(".json")]
        names = sorted(found, key=page_order)
        if len(names) != len(sections) or len(names) > PAGES_LIMIT:
            raise ValueError("rhwp gave %d pages and %d layouts" % (len(sections), len(names)))
        trees = (self._output("tree/" + name) for name in names)
        return len(sections), map_hwp(self._name, paragraphs, sections, trees)

    def _word_map(self, paragraphs: Sequence[Paragraph]) -> tuple[int, MapResult]:
        """The pages of the marked copy and the map of their text. The page count of the clean copy is checked against
        it when its pages are drawn (compile_mapped)."""
        pages, pieces = coloured_pieces(self._output("marked.xml"))
        _, shown = coloured_pieces(self._output("clean.xml"))
        return pages, map_word(self._name, paragraphs, pieces, [piece.printed for piece in shown])

    def _kept(self) -> Path:
        """The folder of the last build's page PDFs. It is bound to the tools and the fonts, which a page's digest
        does not tell."""
        digest = hashlib.sha256(self._tools.names().encode())
        fonts = self._work / FONTS
        for font in _files(fonts):
            name = font.relative_to(fonts).as_posix().encode("utf-8", "surrogateescape")
            digest.update(hashlib.sha256(name).digest() + hashlib.sha256(font.read_bytes()).digest())
        return self._home / KEPT_PAGES / digest.hexdigest()[:16]

    def _take_pages(self) -> None:
        """Copy the last build's page PDFs into the folder the script looks in."""
        have = self._work / "have"
        have.mkdir()
        kept = self._kept()
        for page in kept.iterdir() if kept.is_dir() else ():
            if page.is_file() and not page.is_symlink():
                shutil.copyfile(page, have / page.name)

    def _keep_pages(self) -> None:
        """Keep this build's page PDFs in place of the last one's. A failure costs the next build time only. A link a
        drawing tool left in the folder's place is not kept: the next build would copy what it leads to."""
        if (self._work / "pages").is_symlink():
            return
        kept = self._kept()
        fresh = kept.parent.with_name(".%s.new" % KEPT_PAGES)
        try:
            shutil.rmtree(fresh, ignore_errors=True)
            fresh.mkdir()
            os.rename(self._work / "pages", fresh / kept.name)
            shutil.rmtree(kept.parent, ignore_errors=True)
            os.rename(fresh, kept.parent)
        except OSError:
            shutil.rmtree(fresh, ignore_errors=True)
