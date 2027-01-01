"""A backup's file: a tar archive whose first entry says what every other one must be. Nothing is taken out of an archive
that does not hold exactly that."""

import hashlib
import io
import json
import os
import shutil
import tarfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from limn.home.papers_parse import NotPapers, below, papers_in
from limn.home.rules import ID_RE
from limn.home.values import Moment, PaperId, Papers
from limn.platform.files import settle_folder
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int

SCHEMA = "limn-backup/1"
MANIFEST = "manifest.json"
MANIFEST_MOST = 64 << 20
PIECE = 1 << 20
_loads: Callable[[str | bytes], object] = json.loads


class ArchiveUnusable(Exception):
    """A backup that is no backup, or not a whole one."""


@dataclass(frozen=True)
class Entry:
    """What a file in the archive must be."""

    size: int
    sha256: str


@dataclass(frozen=True)
class Contents:
    """What a backup holds: when it was made, how many pins each paper had, and its files."""

    home: str
    at: Moment
    pins: Mapping[PaperId, int]
    files: Mapping[str, Entry]


def pin_lines(path: Path) -> int:
    """How many pins a pins.jsonl holds, one in a line; none when there is no file."""
    if not path.is_file():
        return 0
    with path.open("rb") as lines:
        return sum(1 for line in lines if line.strip())


def _sum_of(source: IO[bytes], to: IO[bytes] | None = None) -> Entry:
    """The size and hash of what source holds, copied to `to`."""
    digest, size = hashlib.sha256(), 0
    while piece := source.read(PIECE):
        digest.update(piece)
        size += len(piece)
        if to is not None:
            to.write(piece)
    return Entry(size, digest.hexdigest())


def _files_below(folder: Path) -> Iterator[tuple[str, Path]]:
    """Every file below folder with its name there, in order."""
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            yield path.relative_to(folder).as_posix(), path


def pack(folder: Path, to: Path, home: str, version: str, at: Moment, papers: Sequence[PaperId]) -> None:
    """Write everything below folder into the archive to, read it back, and give it its name only then. OSError or
    ArchiveUnusable leave no file behind."""
    files: dict[str, Entry] = {}
    for name, path in _files_below(folder):
        with path.open("rb") as source:
            files[name] = _sum_of(source)
    manifest = {
        "schema": SCHEMA,
        "home": home,
        "version": version,
        "at": at,
        "papers": {paper: pin_lines(folder / "papers" / paper / "state" / "pins.jsonl") for paper in papers},
        "files": {name: [entry.size, entry.sha256] for name, entry in files.items()},
    }
    text = json.dumps(manifest, ensure_ascii=True, indent=1).encode()
    part = to.with_name("." + to.name + ".part")
    try:
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as raw:
            with tarfile.open(fileobj=raw, mode="w:gz") as archive:
                first = tarfile.TarInfo(MANIFEST)
                first.size, first.mode = len(text), 0o600
                archive.addfile(first, io.BytesIO(text))
                for name in files:
                    archive.add(folder / name, name, recursive=False)
            raw.flush()
            os.fsync(raw.fileno())
        unpack(part, None)
        part.rename(to)
    except BaseException:
        with suppress(OSError):
            part.unlink(missing_ok=True)
        raise
    settle_folder(to.parent)


def _contents(text: bytes) -> Contents:
    """The manifest as what the archive must hold."""
    try:
        held = _loads(text)
    except (ValueError, RecursionError) as error:
        raise ArchiveUnusable("its list of contents is no JSON") from error
    if not is_object(held) or held.get("schema") != SCHEMA:
        raise ArchiveUnusable("it is no backup of a home (%s)" % SCHEMA)
    home, at, papers, listed = (held.get(name) for name in ("home", "at", "papers", "files"))
    if not (is_text(home) and is_text(at) and is_object(papers) and is_object(listed)):
        raise ArchiveUnusable("its list of contents is not whole")
    files: dict[str, Entry] = {}
    for name, entry in listed.items():
        size, digest = entry if is_list(entry) and len(entry) == 2 else (None, None)
        if below(name) is None or not is_int(size) or not is_text(digest):
            raise ArchiveUnusable("its list of contents names %r" % name[:80])
        files[name] = Entry(size, digest)
    pins = {PaperId(paper): n for paper, n in papers.items() if ID_RE.fullmatch(paper) and is_int(n)}
    if len(pins) != len(papers):
        raise ArchiveUnusable("its list of papers is not whole")
    return Contents(home, Moment(at), pins, files)


def unpack(path: Path, take: Callable[[str], Path | None] | None) -> Contents:
    """Read a whole backup and check every file in it. A file goes where take says, nowhere for None. ArchiveUnusable,
    or OSError, when it is not what it says; whoever calls throws away what was taken by then."""
    try:
        with tarfile.open(path, "r:gz") as archive:
            first = archive.next()
            if first is None or first.name != MANIFEST or not first.isreg() or first.size > MANIFEST_MOST:
                raise ArchiveUnusable("it is no backup of a home")
            opened = archive.extractfile(first)
            contents = _contents(b"" if opened is None else opened.read())
            seen: set[str] = set()
            while (member := archive.next()) is not None:
                wanted = contents.files.get(member.name)
                source = archive.extractfile(member) if member.isreg() else None
                if wanted is None or source is None or member.size != wanted.size or member.name in seen:
                    raise ArchiveUnusable("it holds %r, which its list of contents does not" % member.name[:80])
                seen.add(member.name)
                place = None if take is None else take(member.name)
                if _read_entry(source, place) != wanted:
                    raise ArchiveUnusable("%s in it is damaged" % member.name)
    except (tarfile.TarError, EOFError, ValueError) as error:
        raise ArchiveUnusable("it cannot be read: %s" % error) from error
    if missing := contents.files.keys() - seen:
        raise ArchiveUnusable("%s is missing in it" % sorted(missing)[0])
    return contents


def _read_entry(source: IO[bytes], place: Path | None) -> Entry:
    """Read one file, and write it to a new file at place."""
    if place is None:
        return _sum_of(source)
    place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as to:
        return _sum_of(source, to)


def papers_of_backup(folder: Path) -> Papers:
    """The list of papers that was taken out of a backup into folder."""
    try:
        read = papers_in(_loads((folder / "papers.json").read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Papers()
    except (ValueError, RecursionError) as error:
        raise ArchiveUnusable("its papers.json is no JSON") from error
    match read:
        case NotPapers(why=why):
            raise ArchiveUnusable("its papers.json: %s" % why)
        case Papers():
            return read


def clear(folder: Path) -> None:
    """Delete a folder of copies, if it is there."""
    shutil.rmtree(folder, ignore_errors=True)
