"""A manuscript on this server's disk: its title and the folder its build copies, and the manuscripts in the folders the
administrator allowed."""

import os
import posixpath
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.home.manuscript_parse import build_root_of, is_main, is_typst, reads, title_in
from limn.home.values import BuildRoot, MainFile, Title
from limn.platform.files import BoundedBytes, read_file_bounded
from limn.platform.text import is_text

READ_MOST = 512 * 1024  # of one source
SOURCES_MOST = 400  # a manuscript's own sources followed for what they read
TEXT_MOST = 8 << 20  # characters of them
DEEPEST = 4  # folders below an allowed one
LISTED_MOST = 300


@dataclass(frozen=True)
class Manuscript:
    """What the disk says of a manuscript: main below folder, and what a build of it copies."""

    folder: Path
    main: MainFile
    title: Title | None
    build_root: BuildRoot


def _text(path: Path) -> str | None:
    """A source's text, None when it is no file that can be read."""
    match read_file_bounded(path, READ_MOST):
        case BoundedBytes(data=data):
            return data.decode("utf-8", "replace")
        case object():
            return None


def _inside(folder: Path, name: str) -> Path | None:
    """The file name below folder, links followed, or None when that leaves it."""
    try:
        real = (folder / name).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return real if real.is_file() and real.is_relative_to(folder.resolve()) else None


def _sources(folder: Path, main: MainFile) -> Iterator[tuple[str, str]]:
    """Every path the manuscript's sources read, with the folder it is counted from. LaTeX counts from the main file's
    folder wherever the \\input stands, Typst from the file's own."""
    home = posixpath.dirname(main)
    waiting, seen, left = [str(main)], {str(main)}, TEXT_MOST
    while waiting and left > 0 and len(seen) < SOURCES_MOST:
        name = waiting.pop()
        path = _inside(folder, name)
        text = None if path is None else _text(path)
        if text is None:
            continue
        left -= len(text)
        here = posixpath.dirname(name) if is_typst(name) else home
        for read in reads(name, text):
            yield here, read
            for ending in ("", ".tex"):
                below = posixpath.normpath(posixpath.join(here, read + ending))
                if below.endswith((".tex", ".typ")) and not below.startswith("..") and below not in seen:
                    seen.add(below)
                    waiting.append(below)


def manuscript_at(folder: Path, main: MainFile) -> Manuscript | None:
    """The manuscript main of folder; None when there is no such file, or it lies outside the folder."""
    path = _inside(folder, main)
    text = None if path is None else _text(path)
    if text is None:
        return None
    return Manuscript(folder, main, title_in(main, text), build_root_of(main, list(_sources(folder, main))))


def allowed(folder: Path, roots: Sequence[Path]) -> Path | None:
    """The real place of folder when it is one of roots or below one, links followed."""
    try:
        real = folder.resolve(strict=True)
        below = any(real.is_relative_to(root.resolve(strict=True)) for root in roots)
    except (OSError, RuntimeError):
        return None
    return real if below and real.is_dir() else None


def manuscripts_below(roots: Sequence[Path]) -> tuple[Manuscript, ...]:
    """The manuscripts in the allowed folders: each folder with a main file in it, a few levels deep. What a main file's
    folder holds further down is its own."""
    found: list[Manuscript] = []
    for root in roots:
        for place, folders, files in os.walk(root):
            here = Path(place)
            folders[:] = sorted(name for name in folders if not name.startswith(".") and is_text(name))
            mains = [
                Manuscript(here, MainFile(name), title_in(name, text), BuildRoot("."))
                for name in sorted(files)
                if name.endswith((".tex", ".typ")) and not name.startswith(".") and is_text(name)
                if not (here / name).is_symlink() and (text := _text(here / name)) is not None and is_main(name, text)
            ]
            found += mains
            if mains or len(here.relative_to(root).parts) >= DEEPEST:
                folders.clear()
            if len(found) >= LISTED_MOST:
                return tuple(found[:LISTED_MOST])
    return tuple(found)
