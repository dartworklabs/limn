"""Warm LaTeX builds and the no-change skip: which files the build copy keeps between builds, when what latexmk left
there may stand for a build, what a build's recipe is (with the digest of what it read), and whether a rebuild may keep
the pages on screen (docs/handbook/build-sync.md §따뜻한 LaTeX와 변경 없는 재빌드).

The byproducts latexmk leaves next to the main file (.aux, .bbl, .fdb_latexmk, .fls, ...) let the next latexmk run only
the steps whose inputs changed. They are a disposable cache: a forced rebuild and every build that does not end ok
clear them, and the next build is cold. Pure: names and decisions only; limn.builds.latex_build and what it calls do the
file work.
"""

import hashlib
import json
import os
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NamedTuple, TypeAlias

from limn.builds.build_history_parse import History
from limn.builds.source_parse import number_pairs
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int

# What latexmk, pdflatex, bibtex/biber and makeindex write next to the main file, named <stem><suffix>.
BYPRODUCT_SUFFIXES = (
    ".aux",
    ".bbl",
    ".bcf",
    ".blg",
    ".fdb_latexmk",
    ".fls",
    ".idx",
    ".ilg",
    ".ind",
    ".lof",
    ".log",
    ".lot",
    ".nav",
    ".out",
    ".run.xml",
    ".snm",
    ".spl",
    ".toc",
    ".vrb",
    ".xdv",
    ".dvi",
    ".ps",
)
# The files latexmk names as targets on its way to the PDF when the rc's $pdf_mode goes through DVI (3, 2) or XDV (5),
# in the order its up-to-date line lists them before <stem>.pdf: kept between builds with the other byproducts, and
# allowed in that line (main_targets).
STEP_ROUTES = ((), (".xdv",), (".dvi",), (".dvi", ".ps"))
OUTPUT_SUFFIXES = (".pdf", ".synctex.gz")  # the build's own output; the copy already never touches *.synctex.gz
# The tools a latexmk run may start, as rc variables whose command's first word names the program: -pdf runs $pdflatex,
# and bibtex, biber and makeindex run when the document needs them. Each defaults to its own name.
TOOL_VARS = ("pdflatex", "bibtex", "biber", "makeindex")
# The tools of the other ways to a PDF a manuscript's own latexmkrc may choose with $pdf_mode: $lualatex (4), $xelatex
# and $xdvipdfmx (5), $latex with $dvipdf (3) or with $dvips and $ps2pdf (2). Only a build with a project rc counts them
# (cold_recipe.cold_digest), so an update of a converter no pdfLaTeX build runs never sends such a build cold.
ENGINE_TOOL_VARS = ("lualatex", "xelatex", "xdvipdfmx", "latex", "dvipdf", "dvips", "ps2pdf")
_ILG_STYLE = "Scanning style file "  # makeindex: "Scanning style file ./style.ist.done (...)" - one dot per few lines
_BLG_STYLE = "The style file: "  # bibtex: "The style file: plain.bst"
_WORD_END = frozenset(" \t'\";")
_UP_TO_DATE = ("Latexmk: All targets (", ") are up-to-date")
_RULE_RUN = "Run number "  # latexmk's line before each rule it runs: "Run number 1 of rule 'pdflatex'"


def byproduct_names(stem: str) -> tuple[str, ...]:
    """The names of the main file's byproducts and outputs (stem + each of BYPRODUCT_SUFFIXES and OUTPUT_SUFFIXES):
    what a forced or failed build clears from the folder latexmk runs in."""
    return tuple(stem + s for s in BYPRODUCT_SUFFIXES + OUTPUT_SUFFIXES)


def kept_paths(out_rel: PurePosixPath, stem: str, source_names: Collection[str]) -> tuple[str, ...]:
    """The paths below the build copy (POSIX, relative) that the copy step neither deletes nor overwrites: the main
    file's byproducts and its PDF in out_rel, the folder latexmk runs in. source_names are the file names the manuscript
    holds in that folder. When one of them is a byproduct name (a manuscript that ships its main.bbl, say), nothing is
    kept: the manuscript's own file is copied and used as it always was, and every build is cold. A committed PDF of
    the same name never counts: the build's PDF is kept, so the committed one never lands where latexmk writes."""
    names = set(source_names)
    if any(stem + s in names for s in BYPRODUCT_SUFFIXES):
        return ()
    return tuple((out_rel / (stem + s)).as_posix() for s in BYPRODUCT_SUFFIXES + (".pdf",))


# The line LaTeX writes to the main file's .aux for each \\include: the .aux of that chapter, relative to the folder TeX
# runs in.
_INCLUDED_AUX = re.compile(r"^\\@input\{([^{}\n]+)\.aux\}", re.MULTILINE)
INCLUDED_MAX = 1000  # chapters whose .aux is kept; those past it are made anew by every build


def included(main_aux: str) -> tuple[str, ...]:
    """What the text of a main file's .aux says was brought in with \\include, in order and once each, as TeX names the
    files without their suffix ('chapters/intro'): at most INCLUDED_MAX, and none that leaves the folder TeX ran in or
    goes through a dot-named part."""
    names = dict.fromkeys(m[1] for m in _INCLUDED_AUX.finditer(main_aux))
    inside = (n for n in names if not any(not part or part.startswith(".") for part in n.split("/")))
    return tuple(inside)[:INCLUDED_MAX]


CONTENTS_MAX = 4 << 20  # bytes of a book's gathered contents lines at most, as many as are read back


def contents(main_aux: str, chapter: Callable[[str], str | None]) -> str:
    """The \\@writefile{toc} lines of a book in the order it is printed: those of the main file's .aux, and in the place
    of each chapter's \\@input those of the chapter (chapter answers the text of its .aux by the name included gives it,
    None when there is none). Cut after the last whole line within CONTENTS_MAX bytes."""
    chapters, room = set(included(main_aux)), CONTENTS_MAX
    kept: list[str] = []
    for line in main_aux.split("\n"):
        named = _INCLUDED_AUX.match(line)
        text = line if named is None else chapter(named[1]) if named[1] in chapters else None
        for row in (text or "").split("\n"):
            if row.startswith("\\@writefile{toc}"):
                room -= len(row.encode("utf-8", "replace")) + 1
                if room < 0:
                    return "".join(kept)
                kept.append(row + "\n")
    return "".join(kept)


class Reads(NamedTuple):
    """The files a build read: inside, relative to the build copy ('a/b.csv'), whose bytes are compared; outside, the
    absolute paths of everything else (TeX Live, a TEXINPUTS folder, the user's format file), whose stat is compared."""

    inside: frozenset[str]
    outside: frozenset[str]


NO_READS = Reads(frozenset(), frozenset())
FilesThere: TypeAlias = Mapping[str, tuple[int, int]]
"""Files by path below a root, each with its size and its mtime in whole seconds, which every copy tool keeps."""
RECIPE_NAME = "recipe.json"  # the sidecar a LaTeX build publishes in its page folder, next to its .fls
RECIPE_FORMAT = 3
# One source line of a .fdb_latexmk rule: "name" mtime size md5 "rule that made it" ("" for a primary source).
_FDB_SOURCE = re.compile(r'^  "((?:[^"\\]|\\.)*)" \S+ \S+ \S+ "([^"]*)"\s*$')


def _split(paths: Collection[str], cwd: str, roots: Sequence[str]) -> Reads:
    """paths, resolved lexically against cwd when relative, split into those strictly below one of roots (named
    relative to it, POSIX) and all others (absolute). A name with a NUL byte is dropped."""
    here = os.path.normpath(cwd)
    bases = [os.path.normpath(r) for r in roots]
    inside: set[str] = set()
    outside: set[str] = set()
    for spelled in paths:
        if not spelled or "\x00" in spelled:
            continue
        full = os.path.normpath(spelled if os.path.isabs(spelled) else os.path.join(here, spelled))
        for base in bases:
            if full.startswith(base + os.sep):
                inside.add(full[len(base) + 1 :].replace(os.sep, "/"))
                break
        else:
            outside.add(full)
    return Reads(frozenset(inside), frozenset(outside))


def fls_reads(text: str, cwd: str, roots: Sequence[str]) -> Reads:
    """Every file a latexmk recorder file (.fls) says pdflatex read and did not write: its `INPUT <path>` lines that no
    `OUTPUT <path>` line names, each resolved lexically against cwd (the folder pdflatex ran in) when relative, split by
    whether it lies strictly below one of roots (the build copy, as a path and resolved), whatever its suffix - data
    files, \\input'd files and figures alike inside; TeX Live's own files outside."""
    read: set[str] = set()
    written: set[str] = set()
    for line in text.split("\n"):
        kind, _, spelled = line.rstrip("\r").partition(" ")
        if kind == "INPUT":
            read.add(spelled)
        elif kind == "OUTPUT":
            written.add(spelled)
    return _split(read - written, cwd, roots)


def fdb_sources(text: str, cwd: str, roots: Sequence[str]) -> Reads:
    """The primary sources of every rule a latexmk database (.fdb_latexmk) records - pdflatex's, and also bibtex's,
    biber's and makeindex's (a .bib, .bst or .ist the .fls never lists): its source lines whose last field, the rule
    that made the file, is empty. Generated files (.aux, .bbl) and the (generated) lists are left out. Split as fls_reads
    does; a line of another shape is skipped."""
    found: set[str] = set()
    for line in text.split("\n"):
        m = _FDB_SOURCE.match(line.rstrip("\r"))
        if m is not None and m.group(2) == "":
            found.add(m.group(1).replace('\\"', '"'))
    return _split(found, cwd, roots)


def union(*reads: Reads) -> Reads:
    """All the files of reads together."""
    return Reads(frozenset().union(*(r.inside for r in reads)), frozenset().union(*(r.outside for r in reads)))


Tokens = Sequence[tuple[str, bytes | None]]


def _digest(groups: Sequence[tuple[bytes, Tokens]]) -> str:
    """32 hex digits of SHA-256 over named groups of (name, token) - a token None for a missing file - in order."""
    h = hashlib.sha256()
    for group, files in groups:
        h.update(group + b"\0")
        for name, token in files:
            h.update(name.encode("utf-8", "surrogateescape") + b"\0" + (b"-" if token is None else b"+" + token))
    return h.hexdigest()[:32]


def reads_digest(inside: Tokens, outside: Tokens) -> str:
    """One digest (32 hex digits) of what a build read: each file inside the copy as (name, SHA-256 of its bytes) and
    each file outside it as (path, its mtime_ns and size), None for a file that is missing, in the order given. A file
    that appears, disappears or changes changes the digest."""
    return _digest(((b"inside", inside), (b"outside", outside)))


def cold_digest(rc_files: Tokens, tools: Tokens, styles: Tokens) -> str:
    """The recipe-level digest (32 hex digits): what latexmk does not track, so a change to it must not meet a warm
    copy. Each latexmkrc latexmk would read, by its bytes; each tool the run may start, as 'var=<real path>' with the
    program's mtime_ns and size (a new TeX Live year on PATH, an in-place update); and each style file named only in a
    side tool's log (makeindex's .ist, bibtex's .bst), by its bytes or stat."""
    return _digest(((b"rc", rc_files), (b"tools", tools), (b"styles", styles)))


def tool_names(rc_texts: Sequence[str], extra: Sequence[str] = ()) -> dict[str, str]:
    """The program each of TOOL_VARS and extra runs, from rc texts in the order latexmk reads them (a later assignment
    wins): the
    first word of a `$pdflatex = '...'` style assignment ('xelatex' for "$pdflatex = 'xelatex %O %S'"), else the
    variable's own name. Only a simple quoted assignment is read; anything else leaves the default, and the rc's own
    bytes are in the cold digest anyway."""
    names = {var: var for var in (*TOOL_VARS, *extra)}
    for text in rc_texts:
        for line in text.splitlines():  # line by line, in linear time, whatever the rc holds
            stripped = line.lstrip()
            if not stripped.startswith("$"):
                continue
            var, eq, value = stripped[1:].partition("=")
            var, value = var.strip(), value.lstrip()
            if not eq or var not in names or value[:1] not in ("'", '"'):
                continue
            word = value[1:].lstrip()
            end = next((i for i, c in enumerate(word) if c in _WORD_END), len(word))
            if end:
                names[var] = word[:end]
    return names


def log_styles(ilg_text: str | None, blg_text: str | None) -> list[str]:
    """The style files a side tool says it read, as it spells them: makeindex's .ilg 'Scanning style file X...' and
    bibtex's .blg 'The style file: X'. latexmk does not track a style given with makeindex -s, so its edit would
    otherwise meet a warm copy that latexmk thinks is up to date."""
    found: list[str] = []
    for line in (ilg_text or "").splitlines():  # line by line, in linear time, whatever the log holds
        if line.startswith(_ILG_STYLE):
            spelled, _, _ = line[len(_ILG_STYLE) :].rpartition("done")
            name = spelled.rstrip(".")
            if spelled.endswith(".") and name:
                found.append(name)
    for line in (blg_text or "").splitlines():
        if line.startswith(_BLG_STYLE):
            name = line[len(_BLG_STYLE) :].strip()
            if name:
                found.append(name)
    return found


def recipe(
    dpi: int,
    main_rel: PurePosixPath,
    latexmk_args: Sequence[str],
    reads: Reads | None,
    digest: str | None,
    styles: Sequence[str],
    cold: str,
    unread: FilesThere | None = None,
) -> dict[str, object]:
    """How a LaTeX build made its pages, besides its fingerprint, as its page folder's RECIPE_NAME holds it: the page
    image dpi, the main file below the build root, latexmk's switches, the files it read (inside and outside the copy)
    and their reads_digest - both None for a build that published no .fls, which no rebuild may then skip - and the
    side tools' style files (log_styles, resolved) and the cold_digest when it finished, which the next build's go-cold
    decision uses with or without a .fls. unread are the files that its text names, that the
    recorder file does not show it read, and that were there - the script of a \\write18, say: any other one that turns
    up is new. It is left out when it is not known."""
    known = {} if unread is None else {"unread": {rel: list(seen) for rel, seen in sorted(unread.items())}}
    return {
        **known,
        "format": RECIPE_FORMAT,
        "dpi": dpi,
        "main": main_rel.as_posix(),
        "latexmk": list(latexmk_args),
        "inside": sorted(reads.inside) if reads is not None else [],
        "outside": sorted(reads.outside) if reads is not None else [],
        "digest": digest if reads is not None else None,
        "styles": list(styles),
        "cold": cold,
    }


@dataclass(frozen=True)
class Recipe:
    """A stored recipe (recipe()): what the next build and every summary ask of it. A field that is None matches nothing.

    styles and cold decide whether a build starts cold. reads, digest and unread say what the build read; reads is None
    for a build without a .fls."""

    styles: tuple[str, ...]
    cold: str
    dpi: int | None
    main: str | None
    latexmk: tuple[str, ...] | None
    reads: Reads | None
    digest: str | None
    unread: FilesThere | None


_loads: Callable[[bytes], object] = json.loads


def _texts(value: object, fits: Callable[[str], bool] = lambda _text: True) -> tuple[str, ...] | None:
    """A JSON list of texts that all fit, else None."""
    if not is_list(value):
        return None
    texts = tuple(filter(is_text, value))
    return texts if len(texts) == len(value) and all(map(fits, texts)) else None


def _names_inside(name: str) -> bool:
    """Can name be a file below the build root, as _split writes it?"""
    return "\x00" not in name and all(part not in ("", ".", "..") for part in name.split("/"))


def _names_outside(name: str) -> bool:
    """Can name be a file by its absolute path?"""
    return "\x00" not in name and os.path.isabs(name)


def parsed_recipe(raw: bytes) -> Recipe | None:
    """The recipe in a page folder's RECIPE_NAME, or None for bytes that are none: another format, or no style files or
    cold digest. A name that no file can have, in what the build read, makes that unknown: such a name would be looked
    for in the copy, the manuscript and the machine."""
    try:
        stored = _loads(raw)
    except (ValueError, RecursionError):
        return None
    if not is_object(stored) or stored.get("format") != RECIPE_FORMAT:
        return None
    styles, cold = _texts(stored.get("styles"), _names_outside), stored.get("cold")
    if styles is None or not is_text(cold):
        return None
    inside, outside = _texts(stored.get("inside"), _names_inside), _texts(stored.get("outside"), _names_outside)
    dpi, main, digest = stored.get("dpi"), stored.get("main"), stored.get("digest")
    reads = None
    if inside is not None and outside is not None and is_text(digest):
        reads = Reads(frozenset(inside), frozenset(outside))
    return Recipe(
        styles=styles,
        cold=cold,
        dpi=dpi if is_int(dpi) else None,
        main=main if is_text(main) else None,
        latexmk=_texts(stored.get("latexmk")),
        reads=reads,
        digest=digest if is_text(digest) else None,
        unread=number_pairs(stored.get("unread")),
    )


def fls_lists(text: str, folder: Path, name: str) -> bool:
    """Does a .fls say its run, started in folder, read the file `name` of that folder?"""
    file = os.path.normpath(folder / name)
    return any(
        line.startswith("INPUT ") and os.path.normpath(folder / line[len("INPUT ") :]) == file
        for line in text.splitlines()
    )


def goes_cold(stored: Recipe | None, cold_now: str) -> bool:
    """Must this build clear the copy's byproducts before latexmk? Yes unless the build on screen recorded a recipe -
    with or without a .fls - whose cold_digest equals cold_now; an unknown recipe (no recipe.json, an older format)
    goes cold too."""
    return stored is None or stored.cold != cold_now


def recipe_matches(
    stored: Recipe | None, dpi: int, main_rel: PurePosixPath, latexmk_args: Sequence[str], digest: str, cold: str
) -> bool:
    """Does the recipe a build stored still hold: the same dpi, main file and switches, `digest` - the reads_digest the
    caller made now over the files the recipe lists (Recipe.reads) - and `cold` - the cold_digest made now - equal to
    the ones it recorded?"""
    return (
        stored is not None
        and stored.reads is not None
        and (stored.dpi, stored.main, stored.latexmk) == (dpi, main_rel.as_posix(), tuple(latexmk_args))
        and (stored.digest, stored.cold) == (digest, cold)
    )


def ran_a_rule(latexmk_output: str) -> bool:
    """Did latexmk start a program in this run, as its output tells?"""
    return any(line.startswith(_RULE_RUN) for line in latexmk_output.splitlines())


def up_to_date_target(latexmk_output: str) -> str | None:
    """What the last 'Latexmk: All targets (X) are up-to-date' line of latexmk's output names (X), or None. latexmk
    4.87 prints that line after every run that ends without an error, a run that compiled too, so it says only which
    targets latexmk ended with - never that it compiled nothing. 4.67 leaves X empty."""
    head, tail = _UP_TO_DATE
    found = None
    for line in latexmk_output.splitlines():  # line by line, in linear time
        line = line.rstrip()
        if line.startswith(head) and line.endswith(tail) and len(line) >= len(head) + len(tail):
            found = line[len(head) : len(line) - len(tail)]
    return found


def vouched(
    latexmk_output: str,
    stem: str,
    warm_copy: bool,
    rc: int | None,
    timed_out: bool,
    pdf_before: tuple[int, int, int] | None,
    pdf_after: tuple[int, int, int] | None,
    is_file: Callable[[str], bool],
) -> bool:
    """May a build publish what latexmk left in a warm copy (the PDF, SyncTeX, .aux) as its own, although this run wrote
    none of it? Only when all hold: the copy is warm, latexmk exited 0 and did not time out, the PDF was there before
    the run and this run did not write it (pdf_before == pdf_after, each its (mtime_ns, size, inode)), and the last
    up-to-date line names <stem>.pdf and nothing else but the steps to it (main_targets; is_file answers for a name in
    the folder latexmk runs in) - an $out_dir, $aux_dir or -jobname of a latexmkrc names another target, and then the
    PDF in the copy is not the one latexmk built."""
    found = up_to_date_target(latexmk_output)
    return (
        warm_copy
        and rc == 0
        and not timed_out
        and pdf_before is not None
        and pdf_after == pdf_before
        and found is not None
        and main_targets(found, stem, is_file)
    )


def main_targets(found: str, stem: str, is_file: Callable[[str], bool]) -> bool:
    """Is found - the targets of latexmk's up-to-date line, joined by spaces - exactly what one way to <stem>.pdf lists
    (STEP_ROUTES: 'main.pdf', 'main.xdv main.pdf' for XeLaTeX, 'main.dvi main.pdf', 'main.dvi main.ps main.pdf')? The
    line does not quote its names, so a route with steps also needs each step file to be in the folder (is_file) and the
    whole of found not to name one file there: a -jobname of 'main.xdv main' prints 'main.xdv main.pdf' for its one
    PDF. latexmk 4.90 lists the files it hands over instead, with commas and the SyncTeX file: 'main.pdf,
    main.synctex.gz'."""
    if found == f"{stem}.pdf, {stem}.synctex.gz":
        return True
    for steps in STEP_ROUTES:
        names = [stem + s for s in (*steps, ".pdf")]
        if found == " ".join(names):
            return not steps or (all(is_file(n) for n in names[:-1]) and not is_file(found))
    return False


def keeps_pages(history: History, current: str, fingerprint: str | None) -> bool:
    """May a rebuild keep page directory `current` (the one on screen) as far as the history says? Only when the last
    finished build (history["last"], limn.builds.build_history_store.load_builds) was ok and made `current`, and `current`'s
    history entry has this fingerprint (not None). A last build that failed or had LaTeX errors never matches, so such a
    manuscript is always rebuilt. The caller also needs the build's recipe to match (recipe_matches)."""
    entry = history["by"].get(current)
    return (
        fingerprint is not None
        and made_last(history, current)
        and entry is not None
        and entry.get("src_hash") == fingerprint
    )


def made_last(history: History, current: str) -> bool:
    """Was the last finished build ok, and is it the one that made page directory `current`?"""
    last = history["last"]
    return last is not None and last["state"] == "ok" and last.get("build") == current
