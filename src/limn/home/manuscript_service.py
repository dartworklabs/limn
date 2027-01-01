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
    """The file name below folder, links followed, or None when that leaves it. folder is named without links: one that
    has become a link since holds nothing."""
    try:
        real = (folder / name).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return real if _holds(folder, real) and real.is_file() else None


def _holds(top: Path, real: Path) -> bool:
    """Whether real is top or below it, and no part of what git keeps there. Both are without links."""
    return real.is_relative_to(top) and ".git" not in map(str.casefold, real.relative_to(top).parts)


def led_away(folder: Path, *names: str) -> bool:
    """Whether links lead folder, or one of names below it, out of the repository that folder is written below. Whoever
    can push to the repository can put a link there, and a paper of it would show what it leads to."""
    tops = [place for place in folder.parents if (place / ".git").exists()]
    try:
        here = folder.resolve()
        below = [(folder / name).resolve() for name in names]
        if any(place.is_symlink() for place in (here, *below)):  # a circle of links, from Python 3.13 on
            return True
        return not all(_holds(top.resolve(), here) for top in tops) or not all(_holds(here, one) for one in below)
    except (OSError, RuntimeError):  # the same before
        return True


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
    """The manuscript main of folder; None when there is no such file, when it lies outside the folder, and when links
    lead the folder out of its repository (led_away)."""
    try:
        here = folder.resolve()  # the place that is looked at and read, should a link come or go meanwhile
        settled = not led_away(folder) and folder.resolve() == here
    except (OSError, RuntimeError):
        return None
    path = _inside(here, main) if settled else None
    text = None if path is None else _text(path)
    if text is None:
        return None
    return Manuscript(folder, main, title_in(main, text), build_root_of(main, list(_sources(here, main))))


def _touches(folder: Path, kept: Sequence[Path]) -> bool:
    """Whether folder is in one of kept or holds one: what the home keeps of every paper is there."""
    return any(folder.is_relative_to(one) or one.is_relative_to(folder) for one in kept)


def allowed(folder: Path, roots: Sequence[Path], kept: Sequence[Path] = ()) -> Path | None:
    """The real place of folder when it is one of roots or below one, links followed. One that the list passes over is
    none: below a folder whose name starts with a dot, or a place of the home's own (kept)."""
    try:
        real = folder.resolve(strict=True)
        tops = [root.resolve(strict=True) for root in roots]
    except (OSError, RuntimeError):
        return None
    below = [real.relative_to(top).parts for top in tops if real.is_relative_to(top)]
    shown = any(not any(part.startswith(".") for part in parts) for parts in below)
    return real if shown and real.is_dir() and not _touches(real, [one.resolve() for one in kept]) else None


def manuscripts_below(roots: Sequence[Path], kept: Sequence[Path] = ()) -> tuple[Manuscript, ...]:
    """The manuscripts in the allowed folders: each folder with a main file in it, a few levels deep. What a main file's
    folder holds further down is its own. The home's own places (kept) are passed over."""
    found: list[Manuscript] = []
    places = [one.resolve() for one in kept]
    for root in roots:
        for place, folders, files in os.walk(root):
            here = Path(place)
            if _touches(here.resolve(), places):
                files.clear()
                if any(here.resolve().is_relative_to(one) for one in places):
                    folders.clear()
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
