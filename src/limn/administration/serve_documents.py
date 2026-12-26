"""Parse and select the documents served by one Limn instance at startup."""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias, TypedDict

from limn.administration.main_file_service import main_candidates
from limn.platform.files import executable_in_tree, listed_path, read_below, resolve_below, tree_part
from limn.platform.lock_files import is_lock_file, not_the_document
from limn.platform.paragraph_parts import FILE_LIMIT, Unreadable
from limn.platform.paragraphs import read_paragraphs
from limn.platform.tex_names import main_name_fault
from limn.platform.text import is_utf8
from limn.runtime.documents import (
    DEFAULT_DOC_KEY,
    DOC_KEY_RE,
    DOC_NAME_MAX,
    DOCS_MAX,
    MAP_SUFFIX,
    NO_APART,
    PARAGRAPH_KINDS,
    TEXT_SUFFIXES,
    Doc,
    DocKind,
    PairDecl,
    RunPaths,
    apart_paths,
    kind_builds_from_source,
    kind_can_pair,
    kind_has_element_map,
    name_suffix,
)
from limn.runtime.startup import APP_NAME, StartupRefused, name_refusal

# ---------------------------------------------------------------- document selection (§Multiple documents)


class DocSpec(TypedDict):
    """One parsed --doc: key, display name, kind (the DocKind its path's suffix names: .tex, .typ, .pdf or
    limn.builds.figure_map.MAP_SUFFIX), build root (src - for a figure document the base of its map's source paths) and main
    file, both resolved."""

    key: str
    name: str
    kind: DocKind
    src: Path
    main: Path


@dataclass(frozen=True)
class DocNotKeyed:
    """The --doc value is not of the form <key>=<name>:<path> (it has no '=')."""

    spec: str


@dataclass(frozen=True)
class DocKeyInvalid:
    """The key before '=' is not [a-z0-9-]{1,24} (DOC_KEY_RE)."""

    key: str


@dataclass(frozen=True)
class DocNameUnseparated:
    """No ':' separates the display name from the path; spec is the whole --doc value."""

    key: str
    spec: str


@dataclass(frozen=True)
class DocNameEmpty:
    """The display name is empty once its whitespace is collapsed."""

    key: str


@dataclass(frozen=True)
class DocNameTooLong:
    """The display name (whitespace collapsed) is longer than DOC_NAME_MAX characters."""

    key: str
    name: str


@dataclass(frozen=True)
class DocNameNotText:
    """The display name is not valid UTF-8, so no JSON answer can hold it."""

    key: str
    name: str


@dataclass(frozen=True)
class DocPathEmpty:
    """Nothing but whitespace follows the ':' after the display name."""

    key: str


@dataclass(frozen=True)
class DocOutsideManuscript:
    """A path resolves outside --manuscript (a security constraint: pins only point at files inside it). part says
    which one - the build root of the '::' form or the plain path; manuscript and path are both resolved."""

    key: str
    part: Literal["root", "path"]
    manuscript: Path
    path: Path


@dataclass(frozen=True)
class DocExtendedMalformed:
    """The '::' form is not exactly one <build root>::<main.tex> with both sides non-empty; path is the path part."""

    key: str
    path: str


@dataclass(frozen=True)
class DocRootMissing:
    """The build root of the '::' form is not an existing folder."""

    key: str
    root: Path


@dataclass(frozen=True)
class DocMainAbsolute:
    """The main file after '::' is absolute; it must be relative to the build root."""

    key: str
    main: Path


@dataclass(frozen=True)
class DocMainOutsideRoot:
    """The main file after '::' resolves outside its build root."""

    key: str
    main: Path


@dataclass(frozen=True)
class DocExtendedWrongKind:
    """The '::' form names a main file that is neither a .tex or .typ manuscript nor a figure map (MAP_SUFFIX) - the form gives a LaTeX or
    a figure document a folder of its own, and a view-only PDF has none."""

    key: str
    main: Path


@dataclass(frozen=True)
class DocFileMissing:
    """The resolved main file is not an existing regular file."""

    key: str
    main: Path


@dataclass(frozen=True)
class DocDotNamed:
    """The build root of the '::' form (part "root") or the file (part "path"), symlinks resolved, has a part below
    --manuscript whose name starts with '.' - dot is the first such part. Nothing there is the manuscript
    (limn.platform.files.tree_part: /api/source and every route reading a named file refuse it), so such a document
    could never be shown, and its history would be a dot-named folder's."""

    key: str
    part: Literal["root", "path"]
    dot: str
    path: Path


@dataclass(frozen=True)
class DocLockFile:
    """The file is what a word processor keeps beside an open document (limn.platform.lock_files), not a document."""

    key: str
    path: Path


@dataclass(frozen=True)
class DocNotReadable:
    """The HWP or Word file cannot be served as it is (unreadable_document); why says so for a person."""

    key: str
    main: Path
    why: str


@dataclass(frozen=True)
class DocKindUnknown:
    """The main file is neither .tex (LaTeX), .typ (Typst), a HWP or Word document (PARAGRAPH_KINDS), .pdf (view-only), a figure map (MAP_SUFFIX, exact case), .md (Markdown)
    nor a text suffix (TEXT_SUFFIXES)."""

    key: str
    main: Path


@dataclass(frozen=True)
class TooManyDocs:
    """More --doc values than DOCS_MAX; count is how many were given."""

    count: int


@dataclass(frozen=True)
class DocKeyRepeated:
    """Two --doc values share a key."""

    key: str


# Why one --doc value cannot be served (parse_doc_arg), and why the --doc list cannot (make_docs adds its own two). All
# are answered the same way: pick_documents() refuses to start with doc_refusal_message()'s text.
DocSpecRefusal: TypeAlias = (
    DocNotKeyed
    | DocKeyInvalid
    | DocNameUnseparated
    | DocNameEmpty
    | DocNameTooLong
    | DocNameNotText
    | DocPathEmpty
    | DocOutsideManuscript
    | DocExtendedMalformed
    | DocRootMissing
    | DocMainAbsolute
    | DocMainOutsideRoot
    | DocExtendedWrongKind
    | DocFileMissing
    | DocDotNamed
    | DocLockFile
    | DocNotReadable
    | DocKindUnknown
)
DocsRefusal: TypeAlias = DocSpecRefusal | TooManyDocs | DocKeyRepeated


def dot_part(path: Path, ms: Path) -> str | None:
    """The first part of path below the manuscript folder ms (both resolved) whose name starts with '.' - the manuscript
    tree's rule (limn.platform.files.tree_part), judged only below ms - or None when it has none or is not below ms.
    Pure."""
    try:
        parts = path.relative_to(ms).parts
    except ValueError:
        return None
    return next((part for part in parts if part.startswith(".")), None)


def map_awaits_build(main: Path, folder: Path) -> bool:
    """Whether a figure document's map main may be missing when the run starts: it names a figure map (MAP_SUFFIX), no
    file or folder is there yet, and the document folder it is read against exists - a fresh clone of a repository that
    does not commit its renders, whose build command writes the map. The caller asks this only for a key that has a
    build command (--doc-build, docs/adr/0059-figure-document-builds.md D8). Reads file metadata only."""
    return main.name.endswith(MAP_SUFFIX) and not main.exists() and folder.is_dir()


def unreadable_document(main: Path) -> str | None:
    """Why the HWP or Word document main cannot be served, or None when it can: it is read once in full, so a password,
    a distribution copy or damage is said when the server starts and not by a failed build."""
    try:
        raw = read_below(main.parent, main.name, FILE_LIMIT)
        if raw is None:
            return "the file cannot be read, or is larger than %d MiB" % (FILE_LIMIT >> 20)
        read_paragraphs(main.name, raw)
    except Unreadable as error:
        return str(error)
    return None


def parse_doc_arg(spec: str, ms: Path, built: Collection[str] = ()) -> DocSpec | DocSpecRefusal:
    """Parses one --doc <key>=<display name>:<path>. The path is relative to --manuscript (recommended) or absolute.

    - `<key>=<name>:a/b/main.tex` - LaTeX (.typ for Typst). The build root is the folder holding that .tex (a/b).
    - `<key>=<name>:a::b/main.tex` - LaTeX (.typ for Typst). The build root is a (the scope copied into the build copy), and
      main is a/b/main.tex. The build runs in the folder holding main (a/b) - used when main reads another
      folder inside the build root via ../.
    - `<key>=<name>:x/report.hwp` (.hwpx, .docx) - a HWP or Word document, whose lines are its paragraphs. One that
      cannot be read is refused with the reason (unreadable_document).
    - `<key>=<name>:x/review.pdf` - a view-only PDF (no rebuild, page/region pins).
    - `<key>=<name>:x/figures.limnmap.json` - a figure document (limn.builds.figure_map.MAP_SUFFIX, exact case): its PDF and
      element map are imported, after its build command when the instance owner gave it one (--doc-build); its folder,
      the base of the map's source paths, is x.
    - `<key>=<name>:a::b/figures.limnmap.json` - a figure document whose folder is a; the map is a/b/figures.limnmap.json.
    key must be [a-z0-9-]{1,24}; name must be 40 characters or fewer with no ':'. The path must be inside
    --manuscript (a security constraint: a pin can only ever point at a file inside the manuscript tree), and neither it
    nor the build root may have a dot-named part below --manuscript once symlinks are resolved (DocDotNamed) - the same
    rule as the shell's `limn add`/`limn doc add` (instance_documents.sh doc_check_path).
    The file must exist (DocFileMissing), except a figure map whose key is in built - the keys given a build command -
    while nothing is there yet and its document folder exists (map_awaits_build): the startup build writes it.
    A name typed composed (NFC) names a file the disk holds taken apart (NFD) and the other way round, and the DocSpec has
    the disk's (limn.platform.files.resolve_below).
    Returns the DocSpec, or the first rule the value breaks (DocSpecRefusal), checked in this order: form, key, name,
    path, then the files. Reads the file system only to resolve the paths and check that they exist."""
    match _named_path(spec):
        case _NamedPath(key=key, name=name, path=path):
            pass
        case (
            DocNotKeyed()
            | DocKeyInvalid()
            | DocNameUnseparated()
            | DocNameEmpty()
            | DocNameTooLong()
            | DocNameNotText()
            | DocPathEmpty()
        ) as refusal:
            return refusal
    ms = ms.resolve()
    match _rooted_place(key, path, ms) if "::" in path else _plain_place(key, path, ms):
        case _DocPlace(root=root, main=main):
            pass
        case (
            DocOutsideManuscript()
            | DocExtendedMalformed()
            | DocRootMissing()
            | DocDotNamed()
            | DocMainAbsolute()
            | DocMainOutsideRoot()
            | DocExtendedWrongKind()
        ) as refusal:
            return refusal
    if not main.is_file() and not (key in built and map_awaits_build(main, root)):
        return DocFileMissing(key, main)
    if is_lock_file(main.name):
        return DocLockFile(key, main)
    if (dot := dot_part(main, ms)) is not None:
        return DocDotNamed(key, "path", dot, main)
    kind = _kind_named(main.name)
    if kind is None:
        return DocKindUnknown(key, main)
    if kind in PARAGRAPH_KINDS.values() and (why := unreadable_document(main)) is not None:
        return DocNotReadable(key, main, why)
    return DocSpec(key=key, name=name, kind=kind, src=root, main=main)


@dataclass(frozen=True)
class _NamedPath:
    """What a --doc value says before any file is looked at: a valid key, a display name with its white space collapsed,
    and the path as it was written, not empty."""

    key: str
    name: str
    path: str


def _named_path(
    spec: str,
) -> (
    _NamedPath
    | DocNotKeyed
    | DocKeyInvalid
    | DocNameUnseparated
    | DocNameEmpty
    | DocNameTooLong
    | DocNameNotText
    | DocPathEmpty
):
    """Take <key>=<display name>:<path> apart, or the first rule of form, key, name or path it breaks. Pure."""
    if "=" not in spec:
        return DocNotKeyed(spec)
    key, rest = spec.split("=", 1)
    key = key.strip()
    if not DOC_KEY_RE.fullmatch(key):
        return DocKeyInvalid(key)
    if ":" not in rest:
        return DocNameUnseparated(key, spec)
    name, path = rest.split(":", 1)
    name = " ".join(name.split())
    if not name:
        return DocNameEmpty(key)
    if len(name) > DOC_NAME_MAX:
        return DocNameTooLong(key, name)
    if not is_utf8(name):
        return DocNameNotText(key, name)
    if not path.strip():
        return DocPathEmpty(key)
    return _NamedPath(key, name, path)


@dataclass(frozen=True)
class _DocPlace:
    """Where a document is, both resolved: its build root and its main file, which may not be there."""

    root: Path
    main: Path


def _path_as_named(text: str, folder: Path) -> str:
    """The path in text: as it is written when a file or a folder of that name is in folder, else without the white
    space around it."""
    return text if text != text.strip() and os.path.lexists(folder / text) else text.strip()


def _in_manuscript(key: str, text: str, part: Literal["root", "path"], ms: Path) -> Path | DocOutsideManuscript:
    """The path in text resolved against the manuscript folder ms (resolved), or the refusal when it lands outside it."""
    path = Path(_path_as_named(text, ms))
    path = path if path.is_absolute() else ms / path
    try:
        return resolve_below(path, ms)
    except ValueError:
        return DocOutsideManuscript(key, part, ms, path.resolve())


def _plain_place(key: str, path: str, ms: Path) -> _DocPlace | DocOutsideManuscript:
    """The place of the plain form: the main file, and the folder that holds it as the build root."""
    main = _in_manuscript(key, path, "path", ms)
    return main if isinstance(main, DocOutsideManuscript) else _DocPlace(main.parent, main)


def _rooted_place(
    key: str, path: str, ms: Path
) -> (
    _DocPlace
    | DocOutsideManuscript
    | DocExtendedMalformed
    | DocRootMissing
    | DocDotNamed
    | DocMainAbsolute
    | DocMainOutsideRoot
    | DocExtendedWrongKind
):
    """The place of the form <build root>::<main file>, or the first rule it breaks: its two sides, the root, the main
    file below it, and a main file of a kind that can have a root of its own."""
    root_text, main_text = path.split("::", 1)
    if "::" in main_text or not root_text.strip() or not main_text.strip():
        return DocExtendedMalformed(key, path)
    root = _in_manuscript(key, root_text, "root", ms)
    if isinstance(root, DocOutsideManuscript):
        return root
    if not root.is_dir():
        return DocRootMissing(key, root)
    if (dot := dot_part(root, ms)) is not None:
        return DocDotNamed(key, "root", dot, root)
    below = Path(_path_as_named(main_text, root))
    if below.is_absolute():
        return DocMainAbsolute(key, below)
    try:
        main = resolve_below(root / below, root)
    except ValueError:
        return DocMainOutsideRoot(key, (root / below).resolve())
    if name_suffix(main.name) not in (".tex", ".typ") and not main.name.endswith(MAP_SUFFIX):
        return DocExtendedWrongKind(key, main)
    return _DocPlace(root, main)


# The kind each suffix of one kind alone names, next to PARAGRAPH_KINDS.
_SUFFIX_KINDS: Mapping[str, DocKind] = {".tex": "tex", ".typ": "typst", ".pdf": "pdf", ".md": "markdown"}


def _kind_named(name: str) -> DocKind | None:
    """The kind of document a file of this name is, None when Limn serves none such. A figure map is known by its whole
    suffix in its exact case: Figures.LIMNMAP.JSON is no map, and no text either. Pure."""
    if name.endswith(MAP_SUFFIX):
        return "figure"
    suffix = name_suffix(name)
    kind = _SUFFIX_KINDS.get(suffix) or PARAGRAPH_KINDS.get(suffix)
    if kind is None and suffix in TEXT_SUFFIXES and not name.lower().endswith(MAP_SUFFIX):
        return "text"
    return kind


def doc_refusal_message(r: DocsRefusal) -> str:
    """The text the server refuses to start with for each --doc refusal (English, as the CLI is)."""
    match r:
        case DocNotKeyed(spec=spec):
            return "--doc takes <key>=<display name>:<path>: %r" % (spec,)
        case DocKeyInvalid(key=key):
            return "a --doc key is 1 to 24 of a-z, 0-9 and '-': %r" % key
        case DocNameUnseparated(key=key, spec=spec):
            return "--doc %s: no ':' between the display name and the path: %r" % (key, spec)
        case DocNameEmpty(key=key):
            return "--doc %s: the display name is empty" % key
        case DocNameTooLong(key=key, name=name):
            return "--doc %s: the display name must be %d characters or fewer: %r" % (key, DOC_NAME_MAX, name)
        case DocNameNotText(key=key, name=name):
            return "--doc %s: the display name is not valid UTF-8: %r" % (key, name)
        case DocPathEmpty(key=key):
            return "--doc %s: the path is empty" % key
        case DocOutsideManuscript(key=key, part=part, manuscript=ms, path=path):
            what = "the build root" if part == "root" else "the path"
            return "--doc %s: %s is outside --manuscript (%s): %s" % (key, what, ms, path)
        case DocExtendedMalformed(key=key, path=text):
            return "--doc %s: the '::' form is one <build root>::<main file>: %r" % (key, text)
        case DocRootMissing(key=key, root=root):
            return "--doc %s: the build root folder does not exist: %s" % (key, root)
        case DocMainAbsolute(key=key, main=main):
            return "--doc %s: the main file after '::' must be relative to the build root: %s" % (key, main)
        case DocMainOutsideRoot(key=key, main=main):
            return "--doc %s: the main file is outside the build root: %s" % (key, main)
        case DocExtendedWrongKind(key=key, main=main):
            return (
                "--doc %s: the '::' form is only for LaTeX (.tex) and Typst (.typ) documents and figure maps (%s): %s"
                % (
                    key,
                    MAP_SUFFIX,
                    main,
                )
            )
        case DocFileMissing(key=key, main=main):
            return "--doc %s: the file does not exist: %s" % (key, main)
        case DocDotNamed(key=key, part=part, dot=dot, path=path):
            what = "the build root" if part == "root" else "the path"
            return (
                "--doc %s: %s has a dot-named part (%s) - Limn never reads a file under a dot-named part of the manuscript "
                "(.git, .env, ...), so it cannot serve this document: %s" % (key, what, dot, path)
            )
        case DocLockFile(key=key, path=path):
            return "--doc %s: %s" % (key, not_the_document(path))
        case DocNotReadable(key=key, main=main, why=why):
            return "--doc %s: this document cannot be read (%s): %s" % (key, why, main)
        case DocKindUnknown(key=key, main=main) if name_suffix(main.name) == ".doc":
            return "--doc %s: the old Word format (.doc) is not accepted; save it as .docx in Word: %s" % (key, main)
        case DocKindUnknown(key=key, main=main):
            return (
                "--doc %s: only .tex (LaTeX), .typ (Typst), .hwp or .hwpx (HWP), .docx (Word), .pdf (view-only), %s (figure), .md (Markdown) or a text suffix (%s) are accepted: %s"
                % (
                    key,
                    MAP_SUFFIX,
                    " ".join(sorted(TEXT_SUFFIXES)),
                    main,
                )
            )
        case TooManyDocs(count=count):
            return "--doc allows at most %d documents (got %d); serve the others from another instance" % (
                DOCS_MAX,
                count,
            )
        case DocKeyRepeated(key=key):
            return "--doc key is given twice: %s" % key


def parse_docs(specs: Sequence[str], ms: Path, built: Collection[str] = ()) -> list[DocSpec] | DocsRefusal:
    """--doc list -> the parsed documents in order, or the first refusal: more than DOCS_MAX values (checked before any
    is parsed), a value parse_doc_arg refuses (built: the keys given a build command, whose figure map may be missing),
    or a key used twice."""
    if len(specs) > DOCS_MAX:
        return TooManyDocs(len(specs))
    out: list[DocSpec] = []
    seen: set[str] = set()
    for spec in specs:
        p = parse_doc_arg(spec, ms, built)
        if not isinstance(p, dict):
            return p
        if p["key"] in seen:
            return DocKeyRepeated(p["key"])
        seen.add(p["key"])
        out.append(p)
    return out


def docs_of(specs: Sequence[DocSpec], paths: RunPaths, builds: Mapping[str, Path] | None = None) -> list[Doc]:
    """The documents of parsed --doc specs over the run's paths (the frozen value the composition root made once the
    state folder was known). A document keyed main whose kind builds from source (kind_builds_from_source) uses the
    state-folder-root layout (root), so it continues a single-document instance's build history. A LaTeX document is
    given what its source list leaves out because another of the specs owns it (apart_paths): the figure folders and
    view-only PDFs inside its build root; any other kind has nothing set apart. builds are the build commands
    pick_doc_builds accepted, by key (relative to the manuscript tree); a document without one has none."""
    commands = builds or {}
    return [
        Doc(
            p["key"],
            p["name"],
            p["kind"],
            src=p["src"],
            main=p["main"],
            root=(p["key"] == DEFAULT_DOC_KEY and kind_builds_from_source(p["kind"])),
            paths=paths,
            apart=(
                apart_paths(p["src"], p["main"], [(o["kind"], o["src"], o["main"]) for o in specs if o is not p])
                if kind_builds_from_source(p["kind"])
                else NO_APART
            ),
            build_command=commands.get(p["key"]),
        )
        for p in specs
    ]


# ---------------------------------------------------------------- build commands (--doc-build, ADR-0059)


@dataclass(frozen=True)
class DocBuildNotKeyed:
    """The --doc-build value is not of the form <key>=<path> (it has no '=')."""

    spec: str


@dataclass(frozen=True)
class DocBuildUnknownKey:
    """No document of this run has the key; known lists the keys it serves, in order (a run without --doc serves
    main alone)."""

    key: str
    known: tuple[str, ...]


@dataclass(frozen=True)
class DocBuildNotFigure:
    """The document keyed so is not a figure document: only a figure document takes a build command."""

    key: str


@dataclass(frozen=True)
class DocBuildRepeated:
    """Two --doc-build values name the same document."""

    key: str


@dataclass(frozen=True)
class DocBuildPathEmpty:
    """Nothing but whitespace follows the '='."""

    key: str


@dataclass(frozen=True)
class DocBuildAbsolute:
    """The path is absolute; a build command is named relative to --manuscript."""

    key: str
    path: str


@dataclass(frozen=True)
class DocBuildOutsideTree:
    """The path, symlinks resolved, leaves the manuscript tree (limn.platform.files.tree_part): it lies outside
    --manuscript, under a dot-named part or in the state folder. path is the path as given."""

    key: str
    path: Path


@dataclass(frozen=True)
class DocBuildNotExecutable:
    """The path names no regular file this process may execute (it is missing, a folder, or has no execute bit)."""

    key: str
    path: Path


# Why the --doc-build list cannot be served (parse_doc_builds, then pick_doc_builds); answered the same way as a --doc
# refusal: the server refuses to start with doc_build_refusal_message()'s text.
DocBuildRefusal: TypeAlias = (
    DocBuildNotKeyed
    | DocBuildUnknownKey
    | DocBuildNotFigure
    | DocBuildRepeated
    | DocBuildPathEmpty
    | DocBuildAbsolute
    | DocBuildOutsideTree
    | DocBuildNotExecutable
)


def _no_file_check(_key: str, _rel: Path) -> DocBuildRefusal | None:
    """parse_doc_builds' default file check: none."""
    return None


def parse_doc_builds(
    specs: Sequence[str],
    kinds: Mapping[str, DocKind],
    check: Callable[[str, Path], DocBuildRefusal | None] = _no_file_check,
) -> dict[str, Path] | DocBuildRefusal:
    """--doc-build <key>=<path> list -> the build command of each named document as a path relative to --manuscript,
    or the first refusal, checked in this order for each value: the form, a key no document of the run has (kinds maps
    each key the run serves to its kind, in order), a document that is not a figure document (kind_has_element_map), a
    key named twice, an empty path, an absolute path, and last what check answers for the key and its path (by default
    nothing: pure, reading no file; pick_doc_builds passes the check of the file itself)."""
    out: dict[str, Path] = {}
    for spec in specs:
        if "=" not in spec:
            return DocBuildNotKeyed(spec)
        key, path = (part.strip() for part in spec.split("=", 1))
        kind = kinds.get(key)
        if kind is None:
            return DocBuildUnknownKey(key, tuple(kinds))
        if not kind_has_element_map(kind):
            return DocBuildNotFigure(key)
        if key in out:
            return DocBuildRepeated(key)
        if not path:
            return DocBuildPathEmpty(key)
        if Path(path).is_absolute():
            return DocBuildAbsolute(key, path)
        refused = check(key, Path(path))
        if refused is not None:
            return refused
        out[key] = Path(path)
    return out


def pick_doc_builds(
    specs: Sequence[str], docs: Sequence[DocSpec] | None, ms: Path, state: Path
) -> dict[str, Path] | DocBuildRefusal:
    """The build commands of a command line (parse_doc_builds against docs - None for a run without --doc, whose one
    document is the LaTeX document main) and then each command's file, judged against the manuscript tree ms and the
    state folder state: refused when, symlinks resolved, it leaves the tree (DocBuildOutsideTree) or is not an
    executable regular file (DocBuildNotExecutable). Reads file metadata only."""
    kinds: dict[str, DocKind] = {d["key"]: d["kind"] for d in docs} if docs is not None else {DEFAULT_DOC_KEY: "tex"}

    def runnable(key: str, rel: Path) -> DocBuildRefusal | None:
        """Why the file rel names cannot be the build command, or None when it can."""
        if tree_part(ms / rel, ms, state) is None:
            return DocBuildOutsideTree(key, rel)
        if executable_in_tree(rel, ms, state) is None:
            return DocBuildNotExecutable(key, rel)
        return None

    return parse_doc_builds(specs, kinds, runnable)


def run_doc_builds(
    specs: Sequence[str], docs: Sequence[DocSpec] | None, ms: Path, state: Path
) -> dict[str, Path] | StartupRefused:
    """The build commands a run starts with (pick_doc_builds), or the refusal to start with its text
    (doc_build_refusal_message)."""
    match pick_doc_builds(specs, docs, ms, state):
        case dict() as builds:
            return builds
        case (
            DocBuildNotKeyed()
            | DocBuildUnknownKey()
            | DocBuildNotFigure()
            | DocBuildRepeated()
            | DocBuildPathEmpty()
            | DocBuildAbsolute()
            | DocBuildOutsideTree()
            | DocBuildNotExecutable()
        ) as refused:
            return StartupRefused(doc_build_refusal_message(refused))


def doc_build_refusal_message(r: DocBuildRefusal) -> str:
    """The text the server refuses to start with for each --doc-build refusal."""
    match r:
        case DocBuildNotKeyed(spec=spec):
            return "--doc-build takes <key>=<path>: %r" % (spec,)
        case DocBuildUnknownKey(key=key, known=known):
            return "--doc-build %s: this run has no document with that key (documents: %s)" % (key, ", ".join(known))
        case DocBuildNotFigure(key=key):
            return "--doc-build %s: only a figure document (%s) takes a build command" % (key, MAP_SUFFIX)
        case DocBuildRepeated(key=key):
            return "--doc-build key is given twice: %s" % key
        case DocBuildPathEmpty(key=key):
            return "--doc-build %s: the path is empty" % key
        case DocBuildAbsolute(key=key, path=path):
            return "--doc-build %s: the path must be relative to --manuscript: %s" % (key, path)
        case DocBuildOutsideTree(key=key, path=path):
            return (
                "--doc-build %s: the path, its links followed, is not in the manuscript (outside the folder, under a "
                "dot-named part, or in the state folder): %s" % (key, path)
            )
        case DocBuildNotExecutable(key=key, path=path):
            return (
                "--doc-build %s: not a regular file that can be executed (missing, a folder, or no execute permission): %s"
                % (
                    key,
                    path,
                )
            )


# ---------------------------------------------------------------- translation pairs (--pair)


@dataclass(frozen=True)
class PairBadShape:
    """The --pair value is not of the form <source key>=<translation key> (no '=', more than one, or an empty side)."""

    raw: str


@dataclass(frozen=True)
class PairUnknownKey:
    """No document of this run has the key."""

    raw: str
    key: str


@dataclass(frozen=True)
class PairSameDocument:
    """Both sides name one document."""

    raw: str


@dataclass(frozen=True)
class PairNotLatex:
    """The document keyed so is not a LaTeX document that can be paired (kind_can_pair)."""

    raw: str
    key: str


@dataclass(frozen=True)
class PairDocumentTwice:
    """The document keyed so is already in a pair, or is named by both sides of this one."""

    raw: str
    key: str


# Why the --pair list cannot be served (parse_pairs); the server refuses to start with pair_refusal_message()'s text.
PairRefusal: TypeAlias = PairBadShape | PairUnknownKey | PairSameDocument | PairNotLatex | PairDocumentTwice


def parse_pairs(values: Sequence[str], docs: Sequence[DocSpec] | None) -> tuple[PairDecl, ...] | PairRefusal:
    """--pair <source key>=<translation key> list -> the declared pairs in the order given, or the first refusal,
    checked in this order for each value: the form, a key no document of the run has (docs - None for a run without
    --doc, whose one document is the LaTeX document main), both sides one document, a side that is not a LaTeX document
    built from source, and a document that is already in a pair. Pure: reads no file."""
    kinds: dict[str, DocKind] = {d["key"]: d["kind"] for d in docs} if docs is not None else {DEFAULT_DOC_KEY: "tex"}
    out: list[PairDecl] = []
    used: set[str] = set()
    for raw in values:
        sides = [part.strip() for part in raw.split("=")]
        if len(sides) != 2 or not all(sides):
            return PairBadShape(raw)
        source, translation = sides
        for key in (source, translation):
            if key not in kinds:
                return PairUnknownKey(raw, key)
        if source == translation:
            return PairSameDocument(raw)
        for key in (source, translation):
            if not kind_can_pair(kinds[key]):
                return PairNotLatex(raw, key)
        for key in (source, translation):
            if key in used:
                return PairDocumentTwice(raw, key)
        used.update((source, translation))
        out.append(PairDecl(source, translation))
    return tuple(out)


def run_pairs(values: Sequence[str], docs: Sequence[DocSpec] | None) -> tuple[PairDecl, ...] | StartupRefused:
    """The pairs a run starts with (parse_pairs), or the refusal to start with its text (pair_refusal_message)."""
    match parse_pairs(values, docs):
        case tuple() as pairs:
            return pairs
        case (PairBadShape() | PairUnknownKey() | PairSameDocument() | PairNotLatex() | PairDocumentTwice()) as refused:
            return StartupRefused(pair_refusal_message(refused))


def pair_refusal_message(r: PairRefusal) -> str:
    """The text the server refuses to start with for each --pair refusal."""
    match r:
        case PairBadShape(raw=raw):
            return "--pair takes <source key>=<translation key>: %r" % (raw,)
        case PairUnknownKey(raw=raw, key=key):
            return "--pair %s: this run has no document with the key %s" % (raw, key)
        case PairSameDocument(raw=raw):
            return "--pair %s: the source and the translation must be two documents" % raw
        case PairNotLatex(raw=raw, key=key):
            return "--pair %s: %s is not a LaTeX document built from the manuscript" % (raw, key)
        case PairDocumentTwice(raw=raw, key=key):
            return "--pair %s: %s is in another pair already (a document belongs to one pair)" % (raw, key)


def make_docs(
    specs: Sequence[str], ms: Path, paths: RunPaths, builds: Mapping[str, Path] | None = None
) -> list[Doc] | DocsRefusal:
    """--doc list -> Doc list over the run paths it is given (parse_docs, then docs_of with the build commands builds,
    by key, whose figure maps may be missing), or parse_docs' refusal."""
    parsed = parse_docs(specs, ms, tuple(builds or {}))
    return docs_of(parsed, paths, builds) if isinstance(parsed, list) else parsed


def doc_start_line(key: str, kind: DocKind, path: str, build_started: bool) -> str:
    """The startup line naming one --doc document: its key padded to ten, its kind's label, its path relative to
    --manuscript and, when startup began its build, "  (build started)". The label is chosen by an exhaustive match on
    kind, so a new DocKind fails the type check until it has a label (reportMatchNotExhaustive)."""
    match kind:
        case "tex":
            label = "LaTeX   "
        case "typst":
            label = "Typst   "
        case "pdf":
            label = "view-only"
        case "figure":
            label = "figure   "
        case "hwp":
            label = "HWP      "
        case "word":
            label = "Word     "
        case "markdown":
            label = "Markdown "
        case "text":
            label = "text     "
    return "doc    %-10s %s %s%s" % (key, label, path, "  (build started)" if build_started else "")


def doc_awaiting_map_line(key: str, path: str) -> str:
    """The startup note under the line of a figure document with a build command whose map is not there yet (a fresh
    clone, map_awaits_build): the startup build runs the command first - with --no-build too, since nothing is imported
    yet (limn.builds.run.command_due_at_startup)."""
    return "note   %-10s no figure map yet (%s) - the startup build runs its build command first" % (key, path)


def detect_main(src: Path) -> Path | StartupRefused:
    """Select the unique LaTeX main or a single Typst file, or refuse with the candidate list."""
    cands = main_candidates(src)
    if len(cands) == 1:
        return cands[0]
    if not cands:
        return StartupRefused(
            "%s: no LaTeX (.tex) or Typst (.typ) main file at the top of %s. Name it with --main, or open a document of "
            "another kind (.docx, .hwp, .hwpx, .pdf, .md) with --doc <key>=<name>:<path>." % (APP_NAME, src)
        )
    suffix = ".typ" if cands[0].suffix.lower() == ".typ" else ".tex"
    listing = "\n".join("  - %s" % p.name for p in cands)
    return StartupRefused(
        "%s: found several top-level %s files under %s. Specify one with --main.\n%s" % (APP_NAME, suffix, src, listing)
    )


@dataclass(frozen=True)
class RunDocuments:
    """What the command line serves: the parsed --doc documents (None without --doc: the single document of --main) and
    the main .tex of the run (the first --doc document whose kind builds from source, else the first document's; else
    --main's or the detected one). The documents are made over the run's paths (docs_of) once the state folder is
    known."""

    docs: list[DocSpec] | None
    main: Path


MAIN_TAKES = "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript"
# Text suffixes (ADR-0029) that are LaTeX's own sources: a file ending in one of them can still be a LaTeX main (latexmk
# builds it like a .tex), so --main keeps accepting them as it did before text documents.
LATEX_OWN_SUFFIXES: frozenset[str] = frozenset({".bib", ".sty", ".cls", ".bst"})


def _main_named(src: Path, main: Path) -> Path:
    """The file --main names in the manuscript folder src, under the name the folder lists it by (listed_path); an
    absolute path, which is no name in the folder, as it is."""
    return main if main.is_absolute() else src / listed_path(src, main)


def main_refusal(main: str) -> StartupRefused | None:
    """The refusal of a --main that names a document no compiler builds, by its suffix alone, with the --doc form that
    opens it; None for a name that may be a LaTeX or Typst main."""
    suffix = name_suffix(main)
    if main.lower().endswith(".md"):
        opened = "a Markdown"
    elif main.lower().endswith(MAP_SUFFIX):
        opened = "a figure"
    elif suffix in PARAGRAPH_KINDS:
        opened = "a HWP or Word"
    elif suffix == ".pdf":
        opened = "a PDF"
    elif suffix in TEXT_SUFFIXES - LATEX_OWN_SUFFIXES:
        opened = "a text"
    elif suffix == ".doc":
        return StartupRefused(
            MAIN_TAKES
            + " - save the old Word format (.doc) as .docx in Word, and serve that with --doc <key>=<name>:<path>"
        )
    else:
        return None
    return StartupRefused("%s - %s document is served with --doc <key>=<name>:%s" % (MAIN_TAKES, opened, main))


def chosen_documents(
    src: Path, specs: Sequence[str], main: str | None, builds: Sequence[str] = ()
) -> RunDocuments | StartupRefused:
    """The documents a command line with manuscript folder src (already resolved) names, or the refusal, in this order: a
    missing manuscript folder, --doc together with --main, a bad --doc, an unsupported --main suffix, no unique
    detected main, a missing or dot-named main, or a --main outside the manuscript root folder. The run's main file is
    the first --doc document whose kind builds from source, else the first document's.

    --main names the LaTeX or Typst main of a single-document run, which builds; it never makes a Markdown or text document. A
    .md there (any case) is refused with the --doc form that registers one (ADR-0025), and so is a text suffix
    (TEXT_SUFFIXES, ADR-0029: plot.py, notes.txt), a PDF and a HWP or Word document, rather than built as LaTeX and failing - except LaTeX's own sources
    (LATEX_OWN_SUFFIXES: .bib .sty .cls .bst), which latexmk builds like a .tex when they hold a document, as before. A
    figure map (MAP_SUFFIX, any case) is refused with the --doc form too. The suffix is name_suffix's: a dotfile named
    .py or ..py has none, on every Python. The main file - given or detected - is refused when, symlinks resolved, it has
    a dot-named part below src (main_dot_refusal), as a --doc path is (DocDotNamed). builds are the --doc-build values:
    a figure document whose key they name may have no map yet (parse_doc_arg); run_doc_builds judges them after."""
    if not src.is_dir():
        return StartupRefused("Manuscript directory does not exist: %s" % src)
    if specs:
        if main:
            return StartupRefused("--doc and --main are not used together - the main file is set via the --doc path.")
        docs = parse_docs(specs, src, {spec.split("=", 1)[0].strip() for spec in builds if "=" in spec})
        if not isinstance(docs, list):
            return StartupRefused(doc_refusal_message(docs))
        first_built = next((d for d in docs if kind_builds_from_source(d["kind"])), docs[0])
        return RunDocuments(docs, first_built["main"])
    if main and (other := main_refusal(main)) is not None:
        return other
    main_file = _main_named(src, Path(main)) if main else detect_main(src)
    if isinstance(main_file, StartupRefused):
        return main_file
    if not main_file.exists():
        return StartupRefused("The main file does not exist: %s" % main_file)
    refused = main_dot_refusal(src, main_file)
    if refused is not None:
        return refused
    if main:
        # Preserve a top-level symlink's filename, which is the name latexmk receives inside the build copy.
        main_file = main_file.parent.resolve() / main_file.name
        if main_file.parent != src:
            message = "--main takes a file at the top of the manuscript folder."
            if name_suffix(main_file.resolve().name) not in (".tex", ".typ"):
                folder = shlex.quote(str(main_file.parent))
                filename = shlex.quote(main_file.name)
                message += f" Name the folder it is in: --manuscript {folder} --main {filename}"
            elif main_file.is_relative_to(src):
                doc = shlex.quote(f"main=본문:.::{main_file.relative_to(src)}")
                message += f" For a main file in a folder below, use --doc {doc}"
            return StartupRefused(message)
    if name_suffix(main_file.name) == ".typ":
        if main_file.is_symlink() or not main_file.is_file():
            return StartupRefused("Typst requires a regular main file inside the manuscript.")
        return RunDocuments(
            [DocSpec(key=DEFAULT_DOC_KEY, name="본문", kind="typst", src=src, main=main_file)], main_file
        )
    return RunDocuments(None, main_file)


def pick_documents(
    src: Path, specs: Sequence[str], main: str | None, builds: Sequence[str] = ()
) -> RunDocuments | StartupRefused:
    """The documents of a command line with manuscript folder src (already resolved), or the refusal: the one chosen_documents
    gives, else that of a name no document can be served by - the manuscript folder's or a document's that no answer can
    tell (startup.name_refusal), or a LaTeX main file's that no build can end with (latex_name_refusal)."""
    match chosen_documents(src, specs, main, builds):
        case StartupRefused() as refused:
            return refused
        case RunDocuments() as picked:
            pass
    other = {doc["key"] for doc in picked.docs or () if doc["kind"] != "tex"}
    named = [("the manuscript folder", src), *(("document %s" % key, file) for key, file in served_files(picked))]
    refusals = [name_refusal(what, path) for what, path in named]
    refusals += [latex_name_refusal(key, file) for key, file in served_files(picked) if key not in other]
    return next(filter(None, refusals), picked)


def latex_name_refusal(key: str, main: Path) -> StartupRefused | None:
    """The refusal of LaTeX document key whose main file has a name no build can end with (tex_names.main_name_fault), or
    None. Pure."""
    fault = main_name_fault(main.name)
    if fault is None:
        return None
    return StartupRefused(
        "limn serve: the name of the main file of document %s %s: %s\nRename it, and start again."
        % (key, fault, main.name)
    )


def served_files(picked: RunDocuments) -> list[tuple[str, Path]]:
    """The (key, main file) of each document the run serves: its --doc documents, else the single document keyed
    DEFAULT_DOC_KEY - what the server judges against the repository's document claims, and what the instance manager
    judges before a start (document_claims_application), so both see the same documents."""
    return [(d["key"], d["main"]) for d in picked.docs] if picked.docs else [(DEFAULT_DOC_KEY, picked.main)]


def main_dot_refusal(src: Path, main_file: Path) -> StartupRefused | None:
    """The refusal of a single document's main file (--main, or the detected one) that, symlinks resolved, has a
    dot-named part below the manuscript folder src (resolved), else None - the --doc rule (DocDotNamed) for --main, and
    the shell's (instance_documents.sh main_check_dot)."""
    try:
        real = main_file.resolve()
    except (OSError, RuntimeError):
        return None
    dot = dot_part(real, src)
    if dot is None:
        return None
    return StartupRefused(
        "The main .tex has a dot-named part (%s) - Limn never reads a file under a dot-named part of the manuscript "
        "(.git, .env, ...), so it cannot serve it: %s" % (dot, real)
    )
