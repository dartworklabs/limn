"""Which files of the manuscript a build read: latexmk's recorder file (.fls), or the record of a build with a line map, as
it is kept with the pages of the build.

The parsed recorder files are kept in the document's own memo (D.input_sets), never in a module global: two servers in
one process share nothing."""

import os
import stat
from collections.abc import Iterable
from pathlib import Path

from limn.builds import typst_parse
from limn.builds.build_history_parse import valid_build_name
from limn.builds.document_store import BuildDoc, cur_pages
from limn.platform.files import read_below

RECORDER_MAX_BYTES = 8 * 1024 * 1024  # a latexmk recorder file (.fls) larger than this is not read
NO_INPUTS: frozenset[str] = frozenset()  # no file: what the build of a document that sets nothing apart read


def fls_inputs(text: str, cwd: Path, roots: Iterable[Path]) -> frozenset[str]:
    """The files of the manuscript a latexmk recorder file (.fls) lists as read: its `INPUT <path>` lines, each resolved
    against cwd - the folder pdflatex ran in - when relative, and kept, whatever their suffix, when they lie strictly
    below one of roots (the build copy as a path and with symlinks resolved), as 'a/b.pdf' or 'a/b.tex' below that
    root. Among them are the figure-set files, which another document may own as a folder or a PDF, the manuscript
    text, one file of which may be another LaTeX document's main file (set_apart), and any other file the build read
    (a .tikz, a .csv), which tells LaTeX documents on one folder apart for a file-only request
    (limn.runtime.documents.doc_for_file). Every consumer asks membership only, so a file of no source list (an .aux)
    changes nothing. The resolution is lexical (`.` and `..` folded, no file asked), so a file that is gone since is
    still named; TeX Live's own files, other lines (PWD, OUTPUT), a name with a NUL byte (no file has one; it would only
    ever be damage) and anything outside the copy are dropped."""
    bases = [os.path.normpath(str(r)) for r in roots]
    here = os.path.normpath(str(cwd))
    found: set[str] = set()
    for line in text.split("\n"):
        if not line.startswith("INPUT "):
            continue
        spelled = line[len("INPUT ") :].rstrip("\r")
        if "\x00" in spelled:
            continue
        full = os.path.normpath(spelled if os.path.isabs(spelled) else os.path.join(here, spelled))
        for base in bases:
            if full.startswith(base + os.sep):
                found.add(full[len(base) + 1 :].replace(os.sep, "/"))
                break
    return frozenset(found)


def read_recorder(path: Path) -> str | None:
    """The text of the recorder file at path, or None when it is not a plain file (a symlink, a folder), is larger than
    RECORDER_MAX_BYTES or cannot be read. Bytes that are not UTF-8 are replaced, so a damaged file lists what its intact
    lines list."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > RECORDER_MAX_BYTES:
            return None
        with open(path, "rb") as fh:
            raw = fh.read(RECORDER_MAX_BYTES + 1)
    except OSError:
        return None
    return None if len(raw) > RECORDER_MAX_BYTES else raw.decode("utf-8", errors="replace")


def unrecorded_inputs(D: BuildDoc) -> frozenset[str]:
    """What a build of D that left no readable recorder file is taken to have read, as 'a/b.tex' below the build root:
    the main files of the other LaTeX documents on that build root (D.apart.mains). Nothing says such a build did not \\input
    them, so they stay D's sources, as every .tex of the tree was before one document's main file could be set apart.
    The figure-set files another document owns are not taken as read: for those an unknown build reads nothing.
    NO_INPUTS for a document with no such main file."""
    return frozenset("/".join(parts) for parts in D.apart.mains) if D.apart.mains else NO_INPUTS


def recorded_inputs(D: BuildDoc, fls: Path) -> frozenset[str]:
    """The files of the manuscript the recorder file at `fls` lists for document D (fls_inputs: relative to D.out, inside
    D.build); unrecorded_inputs(D) when the file is absent or unreadable (read_recorder)."""
    text = read_recorder(fls)
    if text is None:
        return unrecorded_inputs(D)
    return fls_inputs(text, D.out, (D.build, D.build.resolve()))


def _kept_inputs(D: BuildDoc, name: str | None) -> frozenset[str] | None:
    """The files of the manuscript the recorder file kept with the pages of build `name` of D lists - the build on screen when
    name is None - parsed once per file through the document's own memo (D.input_sets). None when that build kept no
    recorder file Limn reads: a name that is not a page directory, a page directory already removed, a build made
    before the rule or with latexmk's recorder switched off, a file that is not plain or is larger than
    RECORDER_MAX_BYTES. Reads the page pointer (name None) and one lstat; the file itself only on a memo miss."""
    if name is None:
        pages = cur_pages(D)
    elif valid_build_name(name):
        pages = D.dir / name
    else:
        return None
    if D.has_line_map:
        raw = read_below(pages, typst_parse.INPUT_NAME, RECORDER_MAX_BYTES)
        try:
            return typst_parse.read_inputs(raw) if raw else None
        except (ValueError, RecursionError):
            return None
    fls = pages / (D.main.stem + ".fls")
    try:
        st = os.lstat(fls)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > RECORDER_MAX_BYTES:
        return None
    key = (str(fls), st.st_mtime_ns, st.st_size, str(D.out), str(D.build))
    return D.input_sets.get(key, lambda: recorded_inputs(D, fls))


def build_inputs(D: BuildDoc, name: str | None = None) -> frozenset[str]:
    """What build `name` of D read, for D's source list - the build on screen when name is None - as 'a/b.pdf' below the
    build root: the files of the manuscript its recorder file lists (_kept_inputs, kept with its pages as
    <D.dir>/<name>/<main>.fls). NO_INPUTS, without touching the disk, for a document that sets nothing apart (D.apart):
    what its build read changes nothing of its list. unrecorded_inputs(D) for a build with no readable recorder file:
    of the files another document owns, such a build read the other LaTeX documents' main files and nothing else."""
    if D.apart.empty:
        return NO_INPUTS
    kept = _kept_inputs(D, name)
    return unrecorded_inputs(D) if kept is None else kept


def build_reads(D: BuildDoc, name: str | None = None) -> frozenset[str]:
    """The files of the manuscript build `name` of D is known to have read - the build on screen when name is None - as
    'a/b.tex' below the build root, whether or not D sets anything apart: what its recorder file lists (_kept_inputs),
    and NO_INPUTS for a build with no readable one. Unlike build_inputs it assumes nothing for such a build: it answers
    which document's build read a file (limn.runtime.documents.doc_for_file), where an unknown build read none."""
    kept = _kept_inputs(D, name)
    return NO_INPUTS if kept is None else kept
