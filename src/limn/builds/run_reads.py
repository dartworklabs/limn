"""What a latexmk run read, and what it would have read had it been there.

From the run's recorder file, the copy's .fdb_latexmk and the names the texts ask for: the reads a recipe holds, the
manuscript files the source record may keep, and the files SyncTeX names."""

import os
import stat
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from pathlib import Path
from typing import NamedTuple

from limn.builds import build_inputs_queries, built_source, source_parse, source_scan_queries, warm
from limn.builds.document_store import BuildDoc
from limn.builds.file_identity_queries import TEXT_CAP, file_digest, head_text, signature, stat_token
from limn.builds.source_list_queries import BUILD_EXCLUDE_DIRS
from limn.platform import synctex, tex_names


def _links_as_the_manuscript(D: BuildDoc, rel: str) -> bool:
    """Does the build copy's file at rel lie in the copy, or where the manuscript's own link of that name leads? A run
    may put a link of its own there, and what that one leads to is no part of the manuscript."""
    real = os.path.realpath(D.build / rel)
    return Path(real).is_relative_to(os.path.realpath(D.build)) or real == os.path.realpath(D.src / rel)


def copy_digest(D: BuildDoc) -> Callable[[Path], bytes | None]:
    """file_digest for files of D's build copy. One that a link of the run's own leads out of the copy is not opened:
    its stat stands for it."""

    def digest(f: Path) -> bytes | None:
        """The digest of the copy's file f."""
        own = _links_as_the_manuscript(D, f.relative_to(D.build).as_posix())
        return file_digest(f) if own else stat_token(str(f))

    return digest


def reads_digest(
    root: Path,
    reads: warm.Reads,
    late: Collection[str] = (),
    digest: Callable[[Path], bytes | None] = file_digest,
) -> str:
    """warm.reads_digest of what reads names, as root - the build copy, or the manuscript itself - and the machine hold
    it now: each file inside root by its bytes (digest), each file outside it by its mtime_ns and size - a TeX Live
    update or a .sty on TEXINPUTS changes them, and a stat costs far less than a read. The files of late stand for no
    content at all, so nothing the manuscript may hold later has this digest."""
    inside = [(r, b"late" if r in late else digest(root / r)) for r in sorted(reads.inside)]
    outside = [(f, b"late" if f in late else stat_token(f)) for f in sorted(reads.outside)]
    return warm.reads_digest(inside, outside)


class _RunReads(NamedTuple):
    """The files a run read, and those of them saved while it ran: which of their contents it read is not known."""

    reads: warm.Reads
    late: frozenset[str]


def build_reads(D: BuildDoc, fls_text: str, began: int | None = None) -> _RunReads:
    """What a build read, from its recorder file's text and the copy's .fdb_latexmk (bibtex's, biber's and makeindex's
    sources, which the .fls never lists). began is the change time every file of the copy had passed when latexmk
    started (run_mark). Inside the copy only the manuscript's own files count, whether or not it still has them: a file
    the run wrote (an epstopdf conversion, the .aux of a chapter) is made anew by every build, also when the manuscript
    holds an old one of that name. A file the run reached outside the copy, through a link or a search path, and
    that was saved after began is late; TeX's own caches (texmf-var) are not, as the run itself fills them. A link that
    the run put in the copy itself (_links_as_the_manuscript) is not followed: what it leads to counts as a file
    outside, and the manuscript's file it took the place of as late."""
    roots = (str(D.build), str(D.build.resolve()))
    fdb = build_inputs_queries.read_recorder(D.out / (D.main.stem + ".fdb_latexmk"))
    found = warm.union(
        warm.fls_reads(fls_text, str(D.out), roots),
        warm.fdb_sources(fdb, str(D.out), roots) if fdb is not None else warm.NO_READS,
    )
    copy = D.build.resolve()
    made = {below(D, name) for name in warm.byproduct_names(D.main.stem)}
    inside: set[str] = set()
    outside = set(found.outside)
    late: set[str] = set()
    for rel in found.inside:
        # os.path.isfile, not Path.is_file: before Python 3.14 the latter raises for a name longer than the file system
        # takes
        file = str(D.build / rel)
        if not os.path.isfile(file) or (rel in made and not os.path.isfile(D.src / rel)):
            continue
        if not _links_as_the_manuscript(D, rel):
            outside.add(os.path.realpath(file))
            if not os.path.isfile(D.src / rel):
                continue
            late.add(rel)
        elif began is not None and changed_after(file, began):
            if Path(os.path.realpath(file)).is_relative_to(copy):
                continue
            late.add(rel)
        inside.add(rel)
    if began is not None:
        late |= {f for f in outside if "texmf-var" not in Path(f).parts and changed_after(f, began)}
    return _RunReads(warm.Reads(frozenset(inside), frozenset(outside)), frozenset(late))


def changed_after(file: str, when: int) -> bool:
    """Was file, or a link of its name, written or put where it is after the change time `when`? False when it is gone."""
    for look in (os.lstat, os.stat):
        try:
            if look(file).st_ctime_ns > when:
                return True
        except OSError:
            return False
    return False


RUN_MARK = ".run-mark"
CLOCK_TICK_S = 2.5  # longer than the coarsest file system clock takes to move


def run_mark(D: BuildDoc) -> int:
    """A change time that every file written so far has reached and every file written from now on passes. It is the
    file system's own: its clock moves in steps of some milliseconds, and the wall clock may differ from it."""
    mark = D.dir / RUN_MARK
    try:
        mark.write_bytes(b"")
        first = mark.stat().st_ctime_ns
        until = time.monotonic() + CLOCK_TICK_S
        while mark.stat().st_ctime_ns == first and time.monotonic() < until:
            time.sleep(0.001)
            mark.write_bytes(b"x")
        return first
    finally:
        mark.unlink(missing_ok=True)


def sought_files(
    D: BuildDoc, reads: warm.Reads, texts: Iterable[tex_names.Names | None]
) -> Mapping[str, frozenset[str]] | None:
    """Which files a build that read `reads` would have read instead, were they there (tex_names.sought), given what
    the texts among them ask for (texts_of); None when they are too many to look for."""
    run_folder = D.out.relative_to(D.build).as_posix()
    if run_folder == ".":
        run_folder = ""
    wanted = tex_names.sought((names for names in texts if names is not None), run_folder, reads.inside, reads.outside)
    if wanted is None:
        return None
    own = {D.pdf_name, *warm.byproduct_names(D.main.stem)}  # what the copy keeps of the last run is no such file
    return {folder: names - own if folder == run_folder else names for folder, names in wanted.items()}


def texts_of(reads: warm.Reads) -> list[str]:
    """The files of a build that are searched for names, in order."""
    return sorted(rel for rel in reads.inside if rel.lower().endswith(tex_names.TEXT_SUFFIXES))


def _copy_texts(D: BuildDoc, reads: warm.Reads) -> Iterator[tex_names.Names | None]:
    """What the texts of D's build copy that a build read ask for, read as copy_digest reads them."""
    return (text_names(D.build / rel) for rel in texts_of(reads) if _links_as_the_manuscript(D, rel))


def _sought_in_copy(D: BuildDoc, reads: warm.Reads) -> Mapping[str, frozenset[str]] | None:
    """sought_files by the texts of D's build copy."""
    return sought_files(D, reads, _copy_texts(D, reads))


def prints_its_own_name(D: BuildDoc, reads: warm.Reads | None) -> bool:
    """Do the texts that the build of `reads` read, as the copy holds them now, print a picture named as D's PDF?"""
    pictures = {tex_names.Asked("picture", name) for name in (D.main.stem, D.pdf_name)}
    texts = _copy_texts(D, reads) if reads is not None else ()
    return any(names is not None and not pictures.isdisjoint(names.asked) for names in texts)


def _there_in_copy(
    D: BuildDoc, wanted: Mapping[str, frozenset[str]], until: int | None = None
) -> dict[str, tuple[int, int]]:
    """files_there of D's build copy, without what a run made: only files the manuscript has too. One that a link leads
    to from there and not, or not so, from the copy is given as the manuscript has it."""
    found: dict[str, tuple[int, int]] = {}
    for rel, seen in files_there(D.build, wanted, until).items():
        own = file_there(D.src / rel)
        if own is not None:
            found[rel] = seen if _links_as_the_manuscript(D, rel) else own
    return found


def seen_unread(D: BuildDoc, made: warm.Reads, began: int) -> warm.FilesThere | None:
    """Which files the run that read `made` would have read, had it looked for nothing before them, were in the copy
    when it began at the change time `began`: the manuscript's, none that a run made. None when they are too many to
    look for."""
    wanted = _sought_in_copy(D, made)
    return None if wanted is None else _there_in_copy(D, wanted, until=began)


def came_in_copy(D: BuildDoc, reads: warm.Reads, unread: warm.FilesThere | None) -> bool:
    """Does the build copy hold a file that the build of `reads` would have read, had it been there, and that it did
    not see (unread)? True also when that is not known: a build is right then, too."""
    wanted = None if unread is None else _sought_in_copy(D, reads)
    return unread is None or wanted is None or bool(new_files(unread, _there_in_copy(D, wanted)))


def text_names(f: Path) -> tex_names.Names | None:
    """The names of files the text at f asks for, or None when it is no small text file."""
    text = head_text(f, TEXT_CAP)
    return None if text is None else tex_names.names_in(text)


def files_there(root: Path, wanted: Mapping[str, frozenset[str]], until: int | None = None) -> warm.FilesThere:
    """Those of the wanted files (sought_files) that lie below root; with until, only those there and unchanged since
    that change time (run_mark). One listing for each folder asks for them, however many names there are."""
    found: dict[str, tuple[int, int]] = {}
    for folder, names in wanted.items():
        if any(part in BUILD_EXCLUDE_DIRS or part == ".git" for part in folder.split("/")):
            continue
        try:
            here = names.intersection(os.listdir(root / folder))
        except (OSError, ValueError):
            continue
        for name in here:
            rel = "%s/%s" % (folder, name) if folder else name
            seen = file_there(root / rel)
            if seen is not None and not (until is not None and changed_after(str(root / rel), until)):
                found[rel] = seen
    return found


def file_there(f: Path) -> tuple[int, int] | None:
    """The size and the mtime in whole seconds of the file at f, or of a link there that leads to none; else None."""
    try:
        st = os.stat(f) if os.path.exists(f) else os.lstat(f)
    except OSError:
        return None
    return None if stat.S_ISDIR(st.st_mode) else (st.st_size, int(st.st_mtime))


def new_files(before: warm.FilesThere, now: warm.FilesThere) -> frozenset[str]:
    """The files of now that a build which left them unread had not seen: those that were not there, and the changed
    ones that TeX does not read itself, since a program the manuscript starts may have (tex_names.TEX_READS)."""
    return frozenset(
        rel
        for rel, seen in now.items()
        if rel not in before
        or (before[rel] != seen and os.path.splitext(rel)[1].lower() not in (*tex_names.TEX_READS, ""))
    )


def sources_read(
    D: BuildDoc, scan: Mapping[str, source_scan_queries.ScannedSource], made: warm.Reads | None
) -> list[str]:
    """The manuscript files whose lines this build's source record may keep (built_source.collect chooses among them
    by suffix and size), as 'a/b.tex' below the build copy: of the files the scan before latexmk had - plain files of
    the copy reached through no link, outside dot folders and the state folder - those the build read. A file read
    through a linked folder is named by where it really lies in the copy, the name the scan and a pick know it by.
    Every file of the scan when what the build read is unknown (made is None: no recorder file) or the copy's root
    cannot be resolved."""
    if made is None:
        return list(scan)
    try:
        base = D.build.resolve()
    except (OSError, RuntimeError):
        return list(scan)
    read: set[str] = set()
    for rel in made.inside:
        try:
            read.add((D.build / rel).resolve().relative_to(base).as_posix())
        except (ValueError, OSError, RuntimeError):
            continue
    return [rel for rel in scan if rel in read]


def below(D: BuildDoc, name: str) -> str:
    """The path below the build copy of a file that TeX names so, '../…' for one outside it."""
    return os.path.relpath(os.path.normpath(D.out / name), D.build)


def synctex_named(D: BuildDoc, syn: Path, scanned: Iterable[str] = ()) -> dict[str, source_parse.InputNames]:
    """The manuscript files this build's SyncTeX file syn names as its inputs (synctex.synctex_inputs), as
    'a/b.tikz' below the build copy: every file a SyncTeX answer of this build can point at, whatever its suffix - a
    .tikz, .pgf, .txt or .ltx read with \\input, a listing printed from its file - which the suffixes of the scan
    (sources_read) leave out. A name is taken from the folder latexmk ran in when it is relative, and kept when it
    lies inside the copy - named by where it really lies there, the name a pick knows it by - and the manuscript has a
    plain file at that path. So a file latexmk or a tool made in the copy alone (an .aux, a .toc) is left out; one the
    checkout also holds (the leftovers of a compile run there) is named, as a pick may be answered from that file; a pick
    on an entry of a .toc is answered by its heading all the same (tex_order.reading_order).
    Empty when the SyncTeX file names nothing that can be read (synctex.synctex_inputs) or the copy's root cannot
    be resolved; the record then holds the scan's files alone."""
    listed = synctex.synctex_inputs(syn)
    if not listed:
        return {}
    try:
        base = D.build.resolve()
    except (OSError, RuntimeError):
        return {}
    # Path.resolve can retain input casing on a case-insensitive volume. The scan has the directory spelling.
    keys: dict[tuple[int, int], str] = {}
    for key in scanned:
        ident = built_source.identity(base / key)
        if ident is not None:
            keys.setdefault(ident, key)
    named: dict[str, source_parse.InputNames] = {}
    for name in listed:
        try:
            path = (D.out / name).resolve()
            rel = path.relative_to(base).as_posix()
        except (ValueError, OSError, RuntimeError):
            continue
        ident = built_source.identity(path)
        if ident is None:
            continue
        key = keys.get(ident, rel)
        if signature(D.src / key) is None:
            continue
        entry = named.setdefault(key, source_parse.InputNames(()))
        if not entry.overflow and source_parse.valid_name(name):
            named[key] = (
                source_parse.InputNames((), True)
                if len(entry.names) == source_parse.FORWARD_NAMES_MAX
                else source_parse.InputNames((*entry.names, name))
            )
    return named
