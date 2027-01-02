"""Find the document a folder or file stands for, and the files it reads outside its own folder."""

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.administration.doctor_rules import choose, latex_references, typst_references
from limn.administration.doctor_values import (
    BrowserText,
    Candidate,
    FigureMap,
    Found,
    Hangul,
    Kind,
    Latex,
    LockFile,
    NoDocument,
    NotADocument,
    OneDocument,
    References,
    SectionWithoutMain,
    SeveralDocuments,
    SourceText,
    TooManyFolders,
    Typst,
    ViewOnlyPdf,
    Word,
)
from limn.administration.document_claims_service import repository_root
from limn.administration.main_file_service import has_document_class, latex_text, main_candidates
from limn.platform.lock_files import is_lock_file, lock_names
from limn.runtime.documents import MAP_SUFFIX, PARAGRAPH_KINDS, TEXT_SUFFIXES, name_suffix

PARAGRAPHS = tuple(PARAGRAPH_KINDS)  # the suffixes of HWP and Word documents
DEPTH = 3  # folders below the given one that are searched
FOLDERS_MAX = 2000  # folders looked into, so that a whole disk given by mistake is given up on
FILES_MAX = 300  # source files followed from one main
SOURCE_MAX = 2_000_000  # characters read of one source file
# Folders that hold copies or other people's files, beside every dot-named one.
PASSED_OVER = frozenset({"node_modules", "__pycache__", "venv", "site-packages", "build", "dist", "out"})
# What Limn does not open, and the program that wrote it can save as a type it does.
EXPORTABLE = frozenset({".doc", ".odt", ".pages", ".pptx", ".rtf"})


def kind_of(file: Path) -> Kind | None:
    """The kind of document a file name says, None for one Limn does not open. A .tex counts as a main here."""
    if file.name.endswith(MAP_SUFFIX):
        return FigureMap()
    suffix = name_suffix(file.name)
    if suffix == ".tex":
        return Latex()
    if suffix == ".typ":
        return Typst()
    if (paragraphs := PARAGRAPH_KINDS.get(suffix)) is not None:
        return Word() if paragraphs == "word" else Hangul()
    if suffix == ".pdf":
        return ViewOnlyPdf()
    return BrowserText() if suffix == ".md" or suffix in TEXT_SUFFIXES else None


@dataclass(frozen=True)
class Below:
    """The folders below one, nearest first. cut_short: there are more than FOLDERS_MAX, and the rest is not listed."""

    folders: tuple[Path, ...]
    cut_short: bool


def folders_below(top: Path) -> Below:
    """The folders up to DEPTH levels below `top`, without links, dot-named ones and PASSED_OVER."""
    found: list[Path] = []
    level = [top]
    for _ in range(DEPTH):
        below: list[Path] = []
        for folder in level:
            try:
                names = sorted(
                    entry.name
                    for entry in os.scandir(folder)
                    if entry.is_dir(follow_symlinks=False)
                    and not entry.name.startswith(".")
                    and entry.name.lower() not in PASSED_OVER
                )
            except OSError:
                continue
            below.extend(folder / name for name in names)
            if len(found) + len(below) > FOLDERS_MAX:
                return Below((*found, *below)[:FOLDERS_MAX], cut_short=True)
        found.extend(below)
        level = below
    return Below(tuple(found), cut_short=False)


def mains_in(folder: Path) -> list[Candidate]:
    """The LaTeX or Typst mains at the top of a folder, as the server detects them."""
    return [Candidate(file, kind) for file in main_candidates(folder) if (kind := kind_of(file)) is not None]


def files_named(folder: Path, *endings: str) -> list[Path]:
    """The visible files of a folder whose name ends so, in any case, in order. Lock files are none."""
    try:
        found = [entry for entry in folder.iterdir() if entry.name.lower().endswith(endings) and entry.is_file()]
    except OSError:
        return []
    return sorted(file for file in found if not (file.name.startswith(".") or is_lock_file(file.name)))


def documents_of_lock(lock: Path) -> tuple[Path, ...]:
    """The files beside a lock file that it can belong to, in order."""
    return tuple(file for file in files_named(lock.parent, "") if lock.name in lock_names(file.name))


def single_files(files: Iterable[Path]) -> list[Candidate]:
    """Files that need no main, each once. A link stands for the file it leads to, in that file's own folder: a server
    opens no document that lies outside its manuscript folder."""
    found = (Candidate(real, kind) for file in files if (kind := kind_of(real := file.resolve())) is not None)
    return list(dict.fromkeys(found))


def pdfs_beside(documents: Sequence[Path]) -> list[Candidate]:
    """The PDFs in the folders of these HWP and Word files. One with the name of such a file is its export."""
    exported = {(file.parent, file.stem) for file in documents}
    folders = dict.fromkeys(file.parent for file in documents)
    found = [file for folder in folders for file in files_named(folder, ".pdf")]
    return single_files(file for file in found if (file.parent, file.stem) not in exported)


def in_folder(folder: Path) -> Found:
    """What a folder stands for: its own main, else the mains below it, else the files that need no main."""
    if own := mains_in(folder):
        return choose(own)
    searched = folders_below(folder)
    below = searched.folders
    # A Typst file below may as well be a template, so there only one named main.typ counts.
    mains = [
        main for sub in below for main in mains_in(sub) if main.kind == Latex() or main.file.name.lower() == "main.typ"
    ]
    if mains:
        return choose(mains)
    for endings in ((MAP_SUFFIX,), PARAGRAPHS, (".pdf",), (".md",)):
        files = files_named(folder, *endings) or [file for sub in below for file in files_named(sub, *endings)]
        if candidates := single_files(files):
            return choose(candidates, pdfs_beside(files) if endings == PARAGRAPHS else ())
    if searched.cut_short:
        return TooManyFolders(folder)
    return NoDocument(folder, tuple(files_named(folder, *sorted(EXPORTABLE))))


def folders_above(file: Path) -> list[Path]:
    """Where the main of a section file may be: its folder and those above it, up to the repository's root. Without a
    repository three levels, and never the home folder."""
    root = repository_root(file.parent)
    if root is not None:
        return [folder for folder in file.parents if folder.is_relative_to(root)]
    return [folder for folder in list(file.parents)[: DEPTH + 1] if not Path.home().is_relative_to(folder)]


def main_of(section: Path) -> Found:
    """The main that reads a .tex file without a document class. The nearest folder with one decides."""
    for folder in folders_above(section):
        mains = [Candidate(file, Latex()) for file in main_candidates(folder) if name_suffix(file.name) == ".tex"]
        readers = [main for main in mains if section in sources_of(main).files]
        if readers:
            match choose(readers):
                case OneDocument(chosen, others):
                    return OneDocument(chosen, others, part=section)
                case SeveralDocuments() as several:
                    return several
    return SectionWithoutMain(section)


def locate(path: Path) -> Found:
    """What a resolved, existing path stands for."""
    if path.is_dir():
        return in_folder(path)
    if is_lock_file(path.name):
        return LockFile(path, documents_of_lock(path))
    kind = kind_of(path)
    if kind is None:
        return NotADocument(path)
    if kind == Latex() and not has_document_class(path):
        return main_of(path)
    return OneDocument(Candidate(path, kind))


def mains_beside(document: Candidate, manuscript: Path) -> list[Candidate]:
    """The other LaTeX and Typst mains of a manuscript folder. Nothing marks a Typst file as a main, so one counts at the
    top and beside the document, and elsewhere only when it is named main.typ."""
    near = (manuscript, document.file.parent)
    found: list[Candidate] = []
    for folder in dict.fromkeys((*near, *folders_below(manuscript).folders)):
        found += [Candidate(file, Latex()) for file in files_named(folder, ".tex") if has_document_class(file)]
        found += [
            Candidate(file, Typst())
            for file in files_named(folder, ".typ")
            if folder in near or file.stem.lower() == "main"
        ]
    return [main for main in found if main.file != document.file]


def references_in(file: Path, kind: Latex | Typst) -> References:
    """The paths one source file names; none for a file that cannot be read."""
    match kind:
        case Latex():
            return latex_references(SourceText(latex_text(file, SOURCE_MAX) or ""))
        case Typst():
            try:
                with file.open(encoding="utf-8", errors="ignore") as source:
                    return typst_references(SourceText(source.read(SOURCE_MAX)))
            except OSError:
                return References((), ())


@dataclass(frozen=True)
class Sources:
    """The source files of one main, itself among them, and the paths they name outside its folder."""

    files: frozenset[Path]
    outside: tuple[Path, ...]


def sources_of(main: Candidate) -> Sources:
    """Follow a main through the files it inputs. LaTeX counts every path from the main's folder, Typst from the
    folder of the file that names it. A path whose folder does not exist is text about a path, not one."""
    folder = main.file.parent
    match main.kind:
        case Latex() | Typst() as kind:
            pass
        case Hangul() | Word() | ViewOnlyPdf() | FigureMap() | BrowserText():
            return Sources(frozenset({main.file}), ())
    ending = ".tex" if kind == Latex() else ""
    seen = {main.file}
    outside: dict[Path, None] = {}
    pending = [main.file]
    while pending and len(seen) <= FILES_MAX:
        file = pending.pop()
        base = folder if kind == Latex() else file.parent
        named = references_in(file, kind)
        for written in named.climbing:
            path = Path(os.path.normpath(base / written))
            if not path.is_relative_to(folder) and path.parent.is_dir():
                outside[path] = None
        for written in named.sources:
            path = Path(os.path.normpath(base / written))
            for source in (path, path.with_name(path.name + ending)):
                if source not in seen and source.is_file():
                    seen.add(source)
                    pending.append(source)
                    break
    return Sources(frozenset(seen), tuple(outside))
