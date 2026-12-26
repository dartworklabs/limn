"""Comparison snapshot, sandbox, and PDF execution for one revision spec."""

import filecmp
import math
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import Literal

from limn.platform.files import atomic_write
from limn.revisions import commit_scope, git_service, pathspec_service
from limn.revisions.array_parse import array_setting
from limn.revisions.comparison import (
    REVISION_FILE_MAX,
    REVISION_FILES_MAX,
    REVISION_PDF_MAX,
    REVISION_TREE_MAX,
    BuildFailure,
    ComparisonBuilt,
    FontsMissing,
    RevisionSpec,
)
from limn.revisions.history_access_service import REVISION_NAMED_FILES
from limn.revisions.listing_parse import (
    PREAMBLE_MAX,
    hide_inline_listings,
    hide_lengths,
    short_verb_characters,
    show_hidden,
    verbatim_environments,
    verbatim_setting,
)
from limn.revisions.macros import text_macros
from limn.revisions.refusal_values import LuaNeeded, StepFailed
from limn.revisions.scope import ScopeRefusal, ScopeUnwritable, UnsafePath, plan_scope_writes
from limn.revisions.status_parse import ComparisonEngine
from limn.revisions.tex_error_parse import MISSING_LETTER, missing_fonts, stopped_early, tex_errors, wanted_engine
from limn.revisions.unmarked_parse import unmarked_text

SNAPSHOT_READ_MAX = 16 * 1024 * 1024  # bytes of files one git process reads for a snapshot; a larger file is read alone
TEXT_COMMANDS_FILE = "textcmd.txt"  # in a job's work folder, beside the old/ and new/ snapshots
# A word of a source file that can be a file's name: \includegraphics[width=2cm]{images/fig1.pdf} has images and fig1.pdf.
NAME_EDGES = rb"\s{}\[\]()<>,;:=%\"'`|\\/"
NAME_WORD = re.compile(rb"[^" + NAME_EDGES + rb"]+")
NAME_EDGE = re.compile(rb"[" + NAME_EDGES + rb"]")
COMPARISON_NOTE = (
    "수식과 표 안, 프리앰블의 매크로, 같은 파일명의 그림 내용 변경은 강조되지 않을 수 있습니다. "
    "그림·서지·스타일 변경은 소스 변경사항도 확인하세요."
)
NO_MARKS_NOTE = "본문에 강조할 문장 차이가 없습니다. 프리앰블·서지·스타일 또는 주석만 바뀌었을 수 있습니다."
UNMARKED_FILES_NOTE = "이 파일의 변경은 강조되지 않았습니다. 소스 변경사항을 확인하세요: %s"
UNMARKED_TEXT_NOTE = "이 명령·환경 안의 변경은 강조되지 않았습니다. 소스 변경사항을 확인하세요: %s"
OWN_ERRORS_NOTE = "원고 자체에 LaTeX 오류가 있어 일부가 빠지거나 다르게 보일 수 있습니다: %s"
OWN_ERRORS_SHOWN = 3
MISSING_FILES_NOTE = "커밋에 없는 파일이라 비교에도 그 글이 없습니다: %s"
UNSETTLED_NOTE = "여러 번 조판해도 쪽 번호와 참조가 고정되지 않아 일부 번호가 맞지 않을 수 있습니다."
UNMARKED_SHOWN = 10  # names in one note; a longer list ends in an ellipsis
NOTED_FILES = REVISION_NAMED_FILES | {".bbl", ".bib", ".bst", ".cls", ".sty"}  # COMPARISON_NOTE speaks of these
# Issue #162: the run with the document's text commands did not build, so the comparison shown is plain latexdiff's.
TEXT_COMMANDS_FALLBACK_NOTE = (
    "원고가 정의한 명령 안까지 강조한 비교가 만들어지지 않아, 그 명령 안의 변경은 강조하지 않고 비교했습니다."
)
TEXT_COMMANDS_FALLBACK_LOG = (
    "limn: the run with the document's text commands (--append-textcmd) did not build; this is plain latexdiff's.\n"
)

# The ways to write an \input that latexdiff --flatten reads over: a quoted name, a name without braces, a space before the
# brace. It also expands no more than the last one of a line.
INPUT_QUOTED = re.compile(rb'\\input[ \t]*(?:\{[ \t]*"([^"{}\\\n]+)"[ \t]*\}|"([^"{}\\\n]+)")')
INPUT_BARE = re.compile(rb"\\input[ \t]+(?:([\w./:+@\x80-\xff-]+)|(?=\{))")
IMPORTS = rb"(?:import|inputfrom|includefrom)"
INPUT_BEFORE_INPUT = re.compile(
    rb"(\\(?:in(?:put|clude)\{[^{}\n]*\}|(?:sub)?" + IMPORTS + rb"\{[^{}\n]*\}[ \t]*\{[^{}\n]*\}))"
    rb"(?=[^%\n]*?\\(?:in(?:put|clude)|(?:sub)?" + IMPORTS + rb")\{)"
)
# The folder of an \import, which stands below the main file's. latexdiff looks for it below the folder it runs in, which
# is the new side's for both sides. Older versions (1.3.1) know \import but not its other name \inputfrom.
IMPORT_ALIAS = re.compile(rb"\\(sub)?inputfrom(?=[ \t]*\{)")
IMPORT_FOLDER = re.compile(rb"(?m)^((?:[^%\n\\]|\\.)*?\\" + IMPORTS + rb"\{)(?=(?:[^{}\\#\n/][^{}\\#\n]*)?\})")
# An \import or \subfile whose names hold a command or an argument, which only TeX can read. latexdiff finds no file for
# it. Behind an \import it then writes a comment, which takes the rest of the line, and for a \subfile it writes one
# without a name, which TeX passes over; so it reads another command instead.
PART_BY_TEX = re.compile(
    rb"\\(?=(?:(?:sub)?" + IMPORTS + rb"[ \t]*\{(?:[^{}\n]*\}\s*\{)?|subfile[ \t]*\{)[^{}\n]*[\\#])"
)
PART_HIDDEN = re.compile(rb"\\Limn(?=(?:(?:sub)?" + IMPORTS + rb"|subfile)\b)")
# The address of a link, in which TeX prints a percent sign and latexdiff starts a comment; and what stands for the sign
# while latexdiff reads.
LINK_ADDRESS = re.compile(rb"\\(?:url|nolinkurl|path|href)[ \t]*(?:\[[^\]\n]*\][ \t]*)?\{[^{}\n]*\}")
LINK_PERCENT = b"LimnLinkPercent"
# A bracket or a group right behind the start of a display formula, which latexdiff takes for arguments of an environment.
FORMULA_START = re.compile(
    rb"((?<!\\)\$\$|(?<!\\)\\\[|\\begin\{(?:(?:equation|eqnarray|align|gather|multline|flalign)\*?|displaymath|math)\})"
    rb"(?=[\[{])"
)
# A picture that holds another of its name, which latexdiff ends at the inner one's end; and what stands before the
# inner one's name while latexdiff reads.
PICTURE_EDGE = re.compile(rb"\\(begin|end)\{(?=(tikzpicture|picture)\})")
INNER_PICTURE = b"LimnInner"
# An \includeonly, which latexdiff knows on one line without spaces; and one in a comment, which it reads as well, with
# what stands for its name.
INCLUDE_ONLY = re.compile(rb"(?m)^((?:[^%\n\\]|\\.)*?\\includeonly)[ \t]*\{([^{}]*)\}")
COMMENTED_ONLY = re.compile(rb"(?m)^((?:[^%\n\\]|\\.)*%[^\n]*?\\)(?=includeonly)")
# The line of latexdiff's preamble that loads ulem, and one that leaves a document's own ulem alone.
LOADS_ULEM = b"\n\\RequirePackage[normalem]{ulem}"
LOADS_ULEM_ONCE = b"\n\\makeatletter\\@ifpackageloaded{ulem}{}{\\RequirePackage[normalem]{ulem}}\\makeatother"
# Without its own patch of ulem, xeCJK sets a marked Hangul or Han passage on one line, which runs off the paper. This goes
# on LOADS_ULEM_ONCE's line, as TeX counts lines in its warnings.
MARKS_XECJK = b"\\makeatletter\\@ifpackageloaded{xeCJK}{\\RequirePackage{xeCJKfntef}}{}\\makeatother"
# A listing whose lines latexdiff marked, and an added line of it with nothing on it, whose sign TeX would print.
MARKED_LISTING = re.compile(rb"\\DIFmodbegin\n.*?\\DIFmodend", re.DOTALL)
ADDED_EMPTY_LINE = re.compile(rb"(?m)^%DIF >[ \t]*$")
# Where a byte that is no UTF-8 stands while latexdiff reads the file as UTF-8: letters of a private plane, from this one.
STRAY_BYTE = 0x10F700
STRAY_BYTES = re.compile(rb"\xf4\x8f[\x9e\x9f][\x80-\xbf]")
# What latexdiff --flatten says of a file it does not find; the groups: the snapshot's side, the file under it, the command.
INPUT_LEFT = re.compile(
    r"Could not find included file /work/(old|new)/(.*)\. I will continue but not expand \|\\(input|include)\{"
)
TEX_LACKS_FILE = "LaTeX Error: File `"
ENGINE_SWITCHES: dict[ComparisonEngine, str] = {"pdflatex": "-pdf", "xelatex": "-pdfxe"}  # latexmk's
UNSETTLED = "needed too many passes"  # latexmk, of a document whose page numbers or index change with every pass
TEX_LOG_MAX = 8 * 1024 * 1024  # bytes of an engine log read


@dataclass(frozen=True)
class TreeFile:
    """One regular file of a commit's build root as `git ls-tree -r -l -z` lists it: its path relative to the build
    root (relative, no ".", ".." or ".git" part, no backslash or control character), its blob id and its size in
    bytes."""

    path: Path
    oid: str
    size: int


@dataclass(frozen=True)
class UnsafeTreeRow:
    """An ls-tree row a snapshot never writes: not a regular file (a symlink, a submodule), outside the build root, a
    name that could leave or confuse the snapshot folder, or a row that does not parse. The snapshot is refused
    (StepFailed("unsafe_snapshot"))."""


@dataclass(frozen=True)
class DotNamedRow:
    """An ls-tree row under a dot-named part of the build root (.private/notes.tex, a/.old/refs.bib, .draft.tex): never
    the manuscript (limn.platform.files.tree_part, the history's pathspec, limn.revisions.pathspec_service.dot_excludes),
    so a
    snapshot neither reads its blob nor writes it, whatever it is."""


def parse_ls_tree_row(row: bytes, prefix: str) -> TreeFile | UnsafeTreeRow | DotNamedRow:
    """One row of `git ls-tree -r -l -z` (the text between two NULs: "<mode> <type> <oid> <size>\\t<name>") read as a
    file under the build root prefix ("" for the repository root, else "<folder>/"), DotNamedRow for one with a
    dot-named part below the build root (a name that could leave or confuse the snapshot folder is still UnsafeTreeRow),
    or UnsafeTreeRow. Pure: it only looks at the bytes; the name is UTF-8 and the object id ASCII, as git writes them."""
    meta, tab, rawname = row.partition(b"\t")
    fields = meta.split()
    if not tab or len(fields) != 4:
        return UnsafeTreeRow()
    mode, kind, oid, size = fields
    try:
        name = rawname.decode("utf-8")
        oid_text = oid.decode("ascii")
    except UnicodeError:
        return UnsafeTreeRow()
    if not name.startswith(prefix):
        return UnsafeTreeRow()
    name = name[len(prefix) :]
    path = Path(name)
    if (
        path.is_absolute()
        or not name
        or any(p in (".", "..", ".git") for p in name.split("/"))
        or "\\" in name
        or any(ord(c) < 32 for c in name)
    ):
        return UnsafeTreeRow()
    if pathspec_service.dot_named(name):
        return DotNamedRow()
    if mode not in (b"100644", b"100755") or kind != b"blob":
        return UnsafeTreeRow()
    try:
        return TreeFile(path, oid_text, int(size))
    except ValueError:
        return UnsafeTreeRow()


def snapshot_over_limits(entries: list[TreeFile]) -> bool:
    """Whether a snapshot of these files is past a file's size or the whole's."""
    return sum(e.size for e in entries) > REVISION_TREE_MAX or any(e.size > REVISION_FILE_MAX for e in entries)


def names_found(data: bytes, wanted: set[bytes], deadline: float) -> set[bytes] | StepFailed:
    """Which of the wanted names are words of a source file, none for a binary file. Holds no more than those: a source
    is the repository's, and its words could be any number."""
    found: set[bytes] = set()
    if b"\0" in data:
        return found
    for i, word in enumerate(NAME_WORD.finditer(data)):
        if not i & 0xFFFF and time.monotonic() >= deadline:
            return StepFailed("snapshot_timeout")
        if word.group() in wanted:
            found.add(word.group())
    return found


def side_sources(dest: Path) -> Iterator[bytes]:
    """The files of a written snapshot that are read for names."""
    for path in dest.rglob("*"):
        if path.is_file() and path.suffix.lower() not in REVISION_NAMED_FILES:
            yield path.read_bytes()


def scope_sources(spec: RevisionSpec) -> list[bytes]:
    """The text a pin's blocks write over the old side (revision_apply_scope), which may name what the old text does not."""
    writes = plan_scope_writes(
        commit_scope.revision_changes(spec.repo, spec.base, spec.head, spec.paths), spec.scope, spec.source
    )
    return [w.data for w in writes if w.data is not None] if isinstance(writes, list) else []


def read_groups(entries: list[TreeFile]) -> Iterator[list[TreeFile]]:
    """entries in their order, in groups of at most SNAPSHOT_READ_MAX bytes; a file past that is a group of its own."""
    group: list[TreeFile] = []
    size = 0
    for entry in entries:
        if group and size + entry.size > SNAPSHOT_READ_MAX:
            yield group
            group, size = [], 0
        group.append(entry)
        size += entry.size
    if group:
        yield group


def write_tree_files(
    spec: RevisionSpec, entries: list[TreeFile], dest: Path, deadline: float
) -> Iterator[bytes | StepFailed]:
    """Writes files of a snapshot under dest from git objects, within deadline, and yields the bytes of each in turn, or
    the step failure, which is the last thing it yields. One git process reads a group of files: `git show` of blobs
    prints them one after another as they are, and each one's size is known."""
    for group in read_groups(entries):
        if time.monotonic() >= deadline:
            yield StepFailed("snapshot_timeout")
            return
        size = sum(entry.size for entry in group)
        ran = git_service.git_exec(
            ["show", "--no-textconv", *(entry.oid for entry in group)],
            spec.repo,
            max(0.01, deadline - time.monotonic()),
            size + 4096,
        )
        if isinstance(ran, StepFailed):
            yield StepFailed("snapshot_timeout") if ran.kind == "timeout" else ran
            return
        rc, data, _ = ran
        if rc != 0 or len(data) != size:
            yield StepFailed("snapshot_blob")
            return
        start = 0
        for entry in group:
            own = data[start : start + entry.size]
            start += entry.size
            target = dest / entry.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(own)
            yield own


def revision_snapshot(spec: RevisionSpec, commit: str, dest: Path, also: Iterable[bytes] = ()) -> None | StepFailed:
    """Write the build root of commit (spec.source) into the new folder dest from git objects - regular files only,
    within the file-count and size limits - and check that spec.main is there. The step failure otherwise. A file under
    a dot-named part of the build root (DotNamedRow) is left out before any blob is read: it is no document's history,
    so neither side of a comparison - nor the latexdiff and latexmk runs over them - ever holds its text; so is a file of
    the state folder (spec.left_out), whatever its row is. Dot-named parts are judged from the manuscript root: a build root or main file with one there (spec.tree_source, spec.main) is
    refused (unsafe_snapshot) before git is asked anything, as no file of it is the manuscript.

    A build root past the size limits has the REVISION_NAMED_FILES that nothing names stand as blank files, and is refused
    if it is still past them. What names one is the other files of the build root and the sources in also (the other side
    of the comparison, a pin's blocks). A build root within the limits is written whole, as a name found here is a guess:
    a blank file is sparse, the real one's size in zeros on no disk, so \\IfFileExists and \\pdffilesize answer as for the
    real one, and reading it fails the build (no reader of pictures takes zeros, and TeX refuses a NUL), so a picture named
    by a macro (fig\\thepage) ends in compile_failed, not in a wrong PDF."""
    if pathspec_service.dot_named(spec.tree_source) or pathspec_service.dot_named(spec.main.as_posix()):
        return StepFailed("unsafe_snapshot")
    prefix = "" if spec.source == "." else spec.source + "/"
    cmd = ["ls-tree", "-r", "-l", "-z", commit]
    if prefix:
        cmd += ["--", ":(literal)" + spec.source]
    ran = git_service.git_exec(cmd, spec.repo, 30, 2 * 1024 * 1024)
    if isinstance(ran, StepFailed):
        return ran
    rc, tree, _ = ran
    if rc != 0:
        return StepFailed("snapshot_read")
    entries: list[TreeFile] = []
    for row in tree.split(b"\0"):
        if not row or spec.left_out.hold(row.partition(b"\t")[2].decode("utf-8", "surrogateescape")):
            continue
        entry = parse_ls_tree_row(row, prefix)
        if isinstance(entry, DotNamedRow):
            continue
        if isinstance(entry, UnsafeTreeRow):
            return StepFailed("unsafe_snapshot")
        entries.append(entry)
    if len(entries) > REVISION_FILES_MAX:
        return StepFailed("snapshot_size")
    held: list[TreeFile] = []
    if snapshot_over_limits(entries):
        held = [e for e in entries if e.path.suffix.lower() in REVISION_NAMED_FILES]
        entries = [e for e in entries if e.path.suffix.lower() not in REVISION_NAMED_FILES]
        if snapshot_over_limits(entries):
            return StepFailed("snapshot_size")
    wanted = {n for e in held for n in (e.path.name.encode(), e.path.stem.encode())}
    found: set[bytes] = set()
    dest.mkdir(parents=True)
    deadline = time.monotonic() + 60
    for data in write_tree_files(spec, entries, dest, deadline):
        if isinstance(data, StepFailed):
            return data
        names = names_found(data, wanted, deadline) if held else found
        if isinstance(names, StepFailed):
            return names
        found |= names
    for data in also if held else ():
        names = names_found(data, wanted, deadline)
        if isinstance(names, StepFailed):
            return names
        found |= names
    needed = [
        e
        for e in held
        if NAME_EDGE.search(e.path.name.encode()) or e.path.name.encode() in found or e.path.stem.encode() in found
    ]
    if snapshot_over_limits(entries + needed):
        return StepFailed("snapshot_size")
    for data in write_tree_files(spec, needed, dest, deadline):
        if isinstance(data, StepFailed):
            return data
    for entry in held:
        target = dest / entry.path
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as blank:
                blank.truncate(entry.size)
    if not (dest / spec.main).is_file():
        return StepFailed("missing_main")
    return None


def revision_apply_scope(spec: RevisionSpec, dest: Path) -> None | ScopeRefusal:
    """Turns dest (a fresh snapshot of the old side) into old + only spec.scope's blocks: re-reads the commit from git
    (deterministic for two SHA-1s), lets revisions.scope.plan_scope_writes() decide, and writes or removes those files under
    dest. Refused as ScopeUnreadable, ScopeMismatch, UnsafePath (also for a symlink or a parent outside dest) or
    ScopeUnwritable (an OSError while writing); the build worker records it like any other failure, and a pin's
    scope_failed is answered from the cache next time."""
    writes = plan_scope_writes(
        commit_scope.revision_changes(spec.repo, spec.base, spec.head, spec.paths), spec.scope, spec.source
    )
    if not isinstance(writes, list):
        return writes
    for w in writes:
        target = dest / w.rel
        if target.is_symlink() or not target.parent.resolve().is_relative_to(dest.resolve()):
            return UnsafePath()
        try:
            if w.data is None:
                if target.is_file():
                    target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(w.data)
        except OSError:
            return ScopeUnwritable()
    return None


def revision_text_commands(
    work: Path, main: Path, text_commands_of: Callable[[str], tuple[str, ...]] = text_macros
) -> list[str]:
    """The latexdiff arguments that mark changes inside the commands the new side's main file defines as text
    (text_commands_of, by default limn.revisions.macros.text_macros): ["--append-textcmd=/work/textcmd.txt"] after writing their names, one per
    line, to work/textcmd.txt - outside both snapshots, so neither the diff nor the build sees it - or [] when there
    are none or the main file cannot be read. latexdiff takes the new side's preamble, so the old side's definitions
    do not count. Reads at most PREAMBLE_MAX bytes of work/new/main; a name list is never passed inline, because
    latexdiff reads an existing file of that name instead."""
    try:
        with (work / "new" / main).open("rb") as f:
            head = f.read(PREAMBLE_MAX)
    except OSError:
        return []
    names = text_commands_of(head.decode("utf-8", errors="replace"))
    if not names:
        return []
    (work / TEXT_COMMANDS_FILE).write_text("".join(name + "\n" for name in names), encoding="ascii")
    return ["--append-textcmd=/work/" + TEXT_COMMANDS_FILE]


def revision_sandbox(work: Path, main_parent: Path, tool: str, args: list[str]) -> list[str] | StepFailed:
    """The bwrap command that runs tool (latexdiff or latexmk) on work: only the TeX installation and throwaway
    snapshots are visible; no host home or network. A missing sandbox or tool, or one outside /usr, is a step failure;
    any other tool is a programming error (ValueError)."""
    if tool not in ("latexdiff", "latexmk"):
        raise ValueError("unsupported revision tool")
    bwrap, found = shutil.which("bwrap"), shutil.which(tool)
    if not bwrap or not found:
        return StepFailed("sandbox_tools")
    exe = Path(found).resolve()
    if not exe.is_relative_to(Path("/usr")):
        return StepFailed("sandbox_system")
    cmd = [bwrap, "--unshare-all", "--die-with-parent", "--clearenv"]
    for path in (
        "/usr",
        "/bin",
        "/lib",
        "/lib64",
        "/etc/alternatives",  # Debian's /usr/bin/bibtex and others are links through it, dangling without it
        "/etc/fonts",
        "/etc/texmf",
        "/var/lib/texmf",
        "/var/cache/fontconfig",
    ):
        if Path(path).exists():
            cmd += ["--ro-bind", path, path]
    cmd += [
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(work),
        "/work",
        "--chdir",
        "/work/new/" + main_parent.as_posix(),
    ]
    # latexmk invokes the engine by name; use the installation's public binary directory,
    # not a symlink-resolved Perl script directory.
    texbin = str(Path(shutil.which("latexmk") or "/usr/bin/latexmk").parent)
    for key, value in {
        "PATH": texbin + ":/usr/bin:/bin",
        "HOME": "/tmp",
        "LANG": "C.UTF-8",
        "TEXMFVAR": "/tmp/texmf-var",
        "TEXMFCONFIG": "/tmp/texmf-config",
        "openin_any": "p",
        "openout_any": "p",
    }.items():
        cmd += ["--setenv", key, value]
    return cmd + ["--", str(exe)] + args


def _in_sandbox(cmd: list[str], work: Path, timeout: float) -> tuple[int, bytes, bytes] | StepFailed:
    """Run a command of revision_sandbox (git_service.revision_exec), with bwrap itself started without an environment.
    --clearenv empties that of the tool alone: bwrap goes on as the first process in there, and what it was started with
    stands in the sandbox's /proc."""
    return git_service.revision_exec(cmd, work, timeout, env={})


def revision_compile(
    spec: RevisionSpec, jobdir: Path, timeout: int, text_commands_of: Callable[[str], tuple[str, ...]] = text_macros
) -> ComparisonBuilt | BuildFailure:
    """Builds the comparison PDF of spec into jobdir/revision.pdf (and jobdir/build.log) inside the bwrap sandbox:
    snapshots of both sides - for a pin scope, old + only its blocks (revision_apply_scope) - with every \\input written
    as latexdiff expands it (spell_inputs), then latexdiff, told the commands text_commands_of finds in the new side's
    main file (revision_text_commands; the parameter is the seam tests use to force a list), then latexmk with the
    manuscript's engine, all engine runs within timeout seconds (_diff_and_build). When a run with a list ends in
    diff_failed or compile_failed, it is built once more with plain latexdiff, and a success says so in its warnings
    (TEXT_COMMANDS_FALLBACK_NOTE) and build log (TEXT_COMMANDS_FALLBACK_LOG). Changed files whose text latexdiff did not
    compare are named in a warning (unmarked_changes). Returns ComparisonBuilt with the warnings
    to show and the engine, or what failed (after a fallback, the plain run's failure); the worker records either."""
    with tempfile.TemporaryDirectory(prefix="work-", dir=jobdir) as tmp:
        work = Path(tmp)
        failed: BuildFailure | None = revision_snapshot(spec, spec.base, work / "old")
        if failed is None:
            old = side_sources(work / "old")  # latexdiff can carry its words into the new side, the pictures they name
            if spec.scope:  # v0.3: the new side is old + only the pin's blocks
                failed = revision_snapshot(
                    spec, spec.base, work / "new", chain(old, scope_sources(spec))
                ) or revision_apply_scope(spec, work / "new")
            else:
                failed = revision_snapshot(spec, spec.head, work / "new", old)
        if failed is not None:
            return failed
        for side in ("old", "new"):
            spell_snapshot_inputs(work / side)
        written = snapshot_names(work / "new")
        text_commands = revision_text_commands(work, spec.main, text_commands_of)
        built = _diff_and_build(spec, work, jobdir, timeout, text_commands, "")
        if text_commands and built in (StepFailed("diff_failed"), StepFailed("compile_failed")):
            # A comparison that built before issue #162 must not stop building because of the list: a macro judged
            # text whose argument is not costs only the markup inside macros. Once, and only after a run with a list
            # (without one the run was already plain). The answer is cached like any other: a ready one is served
            # from the cache, so later requests never repeat the failing run. Only when the plain run fails too is a
            # failure stored, and a whole commit's failure is built again on the next POST by design (it may be
            # transient); that repeats one extra run for a comparison that does not build either way.
            built = _diff_and_build(spec, work, jobdir, timeout, [], TEXT_COMMANDS_FALLBACK_LOG)
            if isinstance(built, ComparisonBuilt):
                built.warnings.insert(0, TEXT_COMMANDS_FALLBACK_NOTE)
        if not isinstance(built, ComparisonBuilt):
            return built
        unmarked = unmarked_changes(work, spec.main.parent, written)
    notes = built.warnings
    if unmarked:
        notes = [UNMARKED_FILES_NOTE % shown_names(unmarked), *(note for note in notes if note != NO_MARKS_NOTE)]
    return ComparisonBuilt([COMPARISON_NOTE, *notes], built.engine)


def shown_names(names: list[str]) -> str:
    """names as a note lists them: the first UNMARKED_SHOWN, and an ellipsis when there are more."""
    more = ", …" if len(names) > UNMARKED_SHOWN else ""
    return ", ".join(names[:UNMARKED_SHOWN]).encode("utf-8", "replace").decode("utf-8") + more


def snapshot_names(side: Path) -> set[str]:
    """The files of a written snapshot, relative to it."""
    return {path.relative_to(side).as_posix() for path in side.rglob("*") if path.is_file()}


def unmarked_changes(work: Path, folder: Path, written: set[str]) -> list[str]:
    """The files among written (snapshot_names of work/new) that TeX itself read in the finished build in folder and that
    are not the same on the old side: latexdiff did not put their text into what it compared, so the PDF has the new
    text without a mark. TeX's own record of its files (latexmk's -recorder) names them; without one, none. Pictures,
    styles and bibliographies (NOTED_FILES) are left out."""
    record = work / "new" / folder / "pin_revision.fls"
    if not record.is_file() or record.stat().st_size > 8 * 1024 * 1024:
        return []
    lines = record.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    read = {line.removeprefix("INPUT ") for line in lines if line.startswith("INPUT ")}
    names = {os.path.relpath(os.path.join("/work/new", folder, name), "/work/new") for name in read} & written
    return sorted(
        name
        for name in names
        if Path(name).suffix.lower() not in NOTED_FILES
        and not ((work / "old" / name).is_file() and filecmp.cmp(work / "old" / name, work / "new" / name, False))
    )


def spell_inputs(data: bytes) -> bytes:
    """A TeX source whose \\input commands latexdiff --flatten can expand: a name without braces or in quotes stands in
    braces, and each command that reads a file ends its line when another one follows. TeX reads the same files either
    way; the words of a listing that shows such a command change their look."""
    data = INPUT_QUOTED.sub(lambda m: b"\\input{%b}" % (m[1] or m[2]), data)
    data = INPUT_BARE.sub(lambda m: b"\\input{%b}" % m[1] if m[1] else b"\\input", data)
    return INPUT_BEFORE_INPUT.sub(rb"\1\n", data)


def spell_snapshot_inputs(side: Path) -> None:
    """Write spell_inputs of every .tex file of a written snapshot over the file."""
    for path in side.rglob("*"):
        if path.suffix.lower() == ".tex" and path.is_file():
            data = path.read_bytes()
            spelled = spell_inputs(data)
            if spelled != data:
                path.write_bytes(spelled)


def name_inner_pictures(data: bytes) -> bytes:
    """A TeX source in which every picture inside another one of its name has INNER_PICTURE before that name."""
    depth: dict[bytes, int] = {}

    def edge(m: re.Match[bytes]) -> bytes:
        """The edge of a picture, renamed when another one of that name is open around it."""
        opens = m[1] == b"begin"
        around = depth.get(m[2], 0) - (not opens)
        depth[m[2]] = max(0, around + opens)
        return m[0] + (INNER_PICTURE if around > 0 else b"")

    return PICTURE_EDGE.sub(edge, data)


def spell_include_only(data: bytes) -> bytes:
    """A TeX source whose \\includeonly latexdiff reads as TeX does: its files without the spaces, line ends and comments
    between them, and none in a comment. Only before the body, where it belongs: a body may print one as an example."""
    head, begin, body = data.partition(b"\\begin{document}")
    if not begin:
        return data
    head = COMMENTED_ONLY.sub(rb"\1Limn", head)
    head = INCLUDE_ONLY.sub(lambda m: b"%b{%b}" % (m[1], re.sub(rb"%[^\n]*|\s", b"", m[2]).strip(b",")), head)
    return head + begin + body


def spell_for_latexdiff(data: bytes, folder: bytes, short_verbs: bytes = b"") -> bytes:
    """A TeX source as only latexdiff may read it: an \\import names its folder from folder, the main file's on this
    side, LINK_PERCENT stands for each bare percent sign in a link's address, so that the rest of the line is compared, a
    space parts the start of a display formula from a bracket or a group (FORMULA_START), a picture inside another has a
    name of its own, and a listing inside a line and a length of plain TeX are hidden (short_verbs:
    hide_inline_listings). TeX would not open that folder (openin_any=p), nor know those names: see spelled_back. The
    space may stay, as TeX skips it there."""
    data = hide_lengths(hide_inline_listings(data, short_verbs))
    data = LINK_ADDRESS.sub(lambda m: re.sub(rb"(?<!\\)%", LINK_PERCENT, m[0]), data)
    data = spell_include_only(data)
    data = name_inner_pictures(FORMULA_START.sub(rb"\1 ", data))
    data = PART_BY_TEX.sub(rb"\\Limn", data)
    return IMPORT_FOLDER.sub(lambda m: m[1] + folder, IMPORT_ALIAS.sub(rb"\\\1import", data))


def hide_stray_bytes(data: bytes) -> bytes:
    """A source that reads as UTF-8: each byte that is none stands as a letter of its own (STRAY_BYTE), which spelled_back
    turns back into the byte."""
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        letters = data.decode("utf-8", errors="surrogateescape")
        return re.sub("[\udc80-\udcff]", lambda m: chr(ord(m[0]) - 0xDC00 + STRAY_BYTE), letters).encode("utf-8")
    return data


def spelled_back(diff: bytes, folders: list[bytes]) -> bytes:
    """latexdiff's output with what spell_for_latexdiff wrote for either side's folder turned back for TeX, with
    latexdiff's preamble loading ulem only where the document has not, and without its sign on the empty lines added to a
    listing."""
    diff = MARKED_LISTING.sub(lambda m: ADDED_EMPTY_LINE.sub(b"", m[0]), diff)
    diff = STRAY_BYTES.sub(lambda m: bytes((ord(m[0].decode("utf-8")) - STRAY_BYTE,)), diff)
    for folder in folders:
        diff = diff.replace(b"{" + folder, b"{")
    diff = diff.replace(b"{" + INNER_PICTURE, b"{").replace(LOADS_ULEM, LOADS_ULEM_ONCE + MARKS_XECJK)
    diff = PART_HIDDEN.sub(rb"\\", diff.replace(b"\\Limnincludeonly", b"\\includeonly"))
    return show_hidden(diff.replace(LINK_PERCENT, b"%"))


def spell_snapshot_for_latexdiff(side: Path, folder: bytes, short_verbs: bytes, encoding: str) -> dict[Path, bytes]:
    """Write spell_for_latexdiff (its folder and short_verbs) of every source of a written snapshot over the file, as text
    of the encoding latexdiff is told (source_encoding, hide_stray_bytes). Returns the files it changed with their bytes
    from before, for the caller to write back: TeX reads some of them itself."""
    before: dict[Path, bytes] = {}
    for path in side.rglob("*"):
        if path.suffix.lower() in (".tex", ".bbl") and path.is_file():
            data = path.read_bytes()
            spelled = spell_for_latexdiff(data, folder, short_verbs)
            if encoding == "utf8":
                spelled = hide_stray_bytes(spelled)
            if spelled != data:
                before[path] = data
                path.write_bytes(spelled)
    return before


def source_encoding(work: Path) -> str:
    """What to tell latexdiff the two snapshots are written in: utf8, or latin1 when they hold letters outside ASCII and
    none of them as UTF-8. Every byte is a letter in Latin-1 and is written back as it was, so this serves any 8-bit
    encoding (cp1252, latin9); TeX reads the one the preamble declares. Files of both kinds stay utf8, as latin1 could
    set a mark inside a UTF-8 letter: hide_stray_bytes makes the others readable."""
    found = "utf8"
    for path in work.rglob("*"):
        if path.suffix.lower() in (".tex", ".bbl") and path.is_file():
            data = path.read_bytes()
            if data.isascii():
                continue
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                found = "latin1"
            else:
                return "utf8"
    return found


def tex_sources(work: Path) -> Iterator[bytes]:
    """The TeX sources, packages and classes both written snapshots hold, one at a time."""
    for path in work.rglob("*"):
        if path.suffix.lower() in (".tex", ".sty", ".cls") and path.is_file():
            yield path.read_bytes()


def files_left_out(log: str) -> list[str] | None:
    """The files of an \\include that latexdiff --flatten, which goes on without a file it does not find, found on neither or
    one side: TeX only warns of such a file, so the manuscript's own PDF is short of it too, and the comparison has to name
    it. None when text may be left out that TeX will not miss and the manuscript has. Not for an \\input of the new side:
    the comparison still has the command, and TeX either finds the file in its own tree (glyphtounicode), never runs the
    command (\\iffalse, verbatim) or stops the build. So for any other command and for an \\input only the old side lacks,
    whose text would all be marked as new."""
    left: dict[str, set[str]] = {"old": set(), "new": set()}
    included: set[str] = set()
    for line in log.splitlines():
        if "Could not find" in line:
            found = INPUT_LEFT.search(line)
            if found is None:
                return None
            if found[3] == "include":
                included.add(found[2])
            else:
                left[found[1]].add(found[2])
    return sorted(included) if left["old"] <= left["new"] else None


def has_blank_files(work: Path) -> bool:
    """Whether a written snapshot holds a stand-in for a file past the size limits (revision_snapshot). Reading one is an
    error the manuscript does not have."""
    for path in work.rglob("*"):
        if path.suffix.lower() in REVISION_NAMED_FILES and path.is_file():
            with path.open("rb") as f:
                head = f.read(64)
            if head and not head.strip(b"\0"):
                return True
    return False


def engine_log(path: Path) -> str:
    """The text of a TeX log, "" when there is none or it is past TEX_LOG_MAX."""
    if not path.is_file() or path.stat().st_size > TEX_LOG_MAX:
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def build_switches(engine: ComparisonEngine) -> list[str]:
    """The latexmk switches of every build here: no latexmkrc, no program a manuscript names, no question."""
    return ["-norc", ENGINE_SWITCHES[engine], "-no-shell-escape", "-interaction=nonstopmode"]


def _latexmk_ran(spec: RevisionSpec, work: Path, engine: ComparisonEngine, args: list[str], deadline: float) -> bool:
    """Whether latexmk with build_switches and args came to an end in the comparison's sandbox before deadline
    (time.monotonic), with or without errors."""
    left = deadline - time.monotonic()
    match revision_sandbox(work, spec.main.parent, "latexmk", [*build_switches(engine), *args]):
        case StepFailed():
            return False
        case list() as cmd:
            match _in_sandbox(cmd, work, max(0.01, left)):
                case StepFailed():
                    return False
                case tuple():
                    return True


def _side_errors(
    spec: RevisionSpec, work: Path, engine: ComparisonEngine, side: str, passes: int, deadline: float
) -> list[str]:
    """The TeX errors of one side of the comparison (old or new) set alone in the comparison's sandbox. One pass is
    without the bibliography and the contents, which the second one reads. [] also when it cannot be set before
    deadline."""
    main = Path("/work") / side / spec.main
    args = ["-cd", "-g", "-f", "-e", "$max_repeat=%d" % passes, "-jobname=pin_own", main.as_posix()]
    if not _latexmk_ran(spec, work, engine, args, deadline):
        return []
    return tex_errors(engine_log(work / side / spec.main.parent / "pin_own.log"))


def _build_past_own_errors(spec: RevisionSpec, work: Path, engine: ComparisonEngine, deadline: float) -> list[str]:
    """After a build that stopped at its first error: the errors of the comparison built past them, when the manuscript has
    every one of them by itself; [] when it has not, or there is no whole PDF. The new side is asked first (_side_errors);
    the old side, whose words the comparison shows too, and the second passes only while one is not found. Every build
    ends before deadline (time.monotonic)."""
    log = work / "new" / spec.main.parent / "pin_revision.log"
    own: set[str] = set()
    asks = iter((("new", 1), ("old", 1), ("new", 2), ("old", 2)))

    def are_own(errors: list[str]) -> bool:
        while not own.issuperset(errors):
            side, passes = next(asks, ("", 0))
            if not side:
                return False
            own.update(_side_errors(spec, work, engine, side, passes, deadline))
        return True

    first = tex_errors(engine_log(log))[:1]
    past = ["-g", "-f", "pin_revision.tex"]
    if not first or not are_own(first) or not _latexmk_ran(spec, work, engine, past, deadline):
        return []
    text = engine_log(log)
    errors = tex_errors(text)
    # XeTeX leaves the pages before such an end as a PDF, where pdfTeX leaves none.
    return errors if not stopped_early(text) and are_own(errors) else []


@dataclass(frozen=True)
class _Typeset:
    """The comparison's PDF stands beside its pin_revision.tex, set by engine, with what latexmk printed and the notes of
    how it was set."""

    engine: ComparisonEngine
    printed: str
    notes: list[str]


@dataclass(frozen=True)
class _NotTypeset:
    """An engine gave no comparison to show: why, what latexmk printed, and the engine its first error asks for instead
    (wanted_engine)."""

    failure: BuildFailure
    printed: str
    wants: Literal["xelatex", "lualatex"] | None = None


def _clear_outputs(spec: RevisionSpec, work: Path) -> None:
    """Remove what a run may have left, or a commit may hold, under the names of the comparison's own files, all but its
    source: it must never pass for a fresh PDF or influence latexmk."""
    folder = spec.main.parent
    for stale in chain(
        (work / "new" / folder).glob("pin_revision.*"),
        *((work / side / folder).glob("pin_own.*") for side in ("old", "new")),
    ):
        if stale.is_file() and stale.name != "pin_revision.tex":
            stale.unlink()


def _typeset(
    spec: RevisionSpec, work: Path, engine: ComparisonEngine, left_to_tex: bool, deadline: float
) -> _Typeset | _NotTypeset:
    """latexmk with engine over the pin_revision.tex in work/new, before deadline (time.monotonic). A build that stops at a
    TeX error counts when the manuscript has the same errors by itself (_build_past_own_errors), which a note names, as
    does one whose numbers never settle. Not one that lacks letters for want of a font. left_to_tex: latexdiff left a file
    to TeX that it did not find."""
    out = work / "new" / spec.main.parent
    _clear_outputs(spec, work)
    cmd = revision_sandbox(
        work, spec.main.parent, "latexmk", [*build_switches(engine), "-halt-on-error", "pin_revision.tex"]
    )
    if isinstance(cmd, StepFailed):
        return _NotTypeset(cmd, "")
    ran = _in_sandbox(cmd, work, max(1, math.ceil(deadline - time.monotonic())))
    if isinstance(ran, StepFailed):
        return _NotTypeset(ran, "")
    rc, stdout, stderr = ran
    printed = (stdout + stderr).decode("utf-8", errors="replace")
    halted = engine_log(out / "pin_revision.log")
    notes: list[str] = []
    if rc != 0:
        fonts, wants = missing_fonts(halted), wanted_engine(halted)
        if left_to_tex and TEX_LACKS_FILE in printed:
            return _NotTypeset(StepFailed("diff_failed"), printed)
        if UNSETTLED in printed and not tex_errors(halted):
            notes.append(UNSETTLED_NOTE)
        elif (
            wants in (None, engine, "lualatex")
            and not has_blank_files(work)
            and (errors := _build_past_own_errors(spec, work, engine, deadline))
        ):
            past = engine_log(out / "pin_revision.log")
            fonts = missing_fonts(past)
            if fonts and MISSING_LETTER in past:
                return _NotTypeset(FontsMissing(fonts), printed)
            more = " …" if len(errors) > OWN_ERRORS_SHOWN else ""
            notes.append(OWN_ERRORS_NOTE % " / ".join(errors[:OWN_ERRORS_SHOWN]) + more)
        else:
            return _NotTypeset(FontsMissing(fonts) if fonts else StepFailed("compile_failed"), printed, wants)
    pdf = out / "pin_revision.pdf"
    if not pdf.is_file() or pdf.stat().st_size > REVISION_PDF_MAX:
        return _NotTypeset(StepFailed("compile_failed"), printed)
    if not pdf.read_bytes().startswith(b"%PDF-"):
        return _NotTypeset(StepFailed("invalid_pdf"), printed)
    return _Typeset(engine, printed, notes)


def _typeset_with_its_engine(
    spec: RevisionSpec, work: Path, left_to_tex: bool, deadline: float
) -> _Typeset | _NotTypeset:
    """_typeset with the engine the manuscript is set with.

    A manuscript that asks for XeLaTeX (spec.asked_engine) gets it, and pdfLaTeX when that does not compile. Any other
    gets pdfLaTeX, and XeLaTeX only when the first error asks for it (wanted_engine): the packages that need it say so
    themselves, where their names in the source do not tell whether an engine loads them. Of two failures XeLaTeX's is
    told. A manuscript that asks for
    LuaLaTeX and that neither sets ends in LuaNeeded. Both runs end before deadline."""
    asked = spec.asked_engine == "xelatex"
    tried = _typeset(spec, work, "xelatex" if asked else "pdflatex", left_to_tex, deadline)
    match tried:
        case _NotTypeset(failure=StepFailed(kind="compile_failed") | FontsMissing(), wants=wants) if (
            asked or wants == "xelatex"
        ):
            again = _typeset(spec, work, "pdflatex" if asked else "xelatex", left_to_tex, deadline)
        case _Typeset() | _NotTypeset():
            again = tried
    match tried if asked else again, again:
        case (_, _Typeset() as made):
            return made
        case (_NotTypeset(failure=StepFailed(kind="compile_failed"), wants=wants) as told, _) if "lualatex" in (
            spec.asked_engine,
            wants,
        ):
            return _NotTypeset(LuaNeeded(), told.printed)
        case (told, _):
            return told


def _diff_and_build(
    spec: RevisionSpec, work: Path, jobdir: Path, timeout: int, text_commands: list[str], log_note: str
) -> ComparisonBuilt | BuildFailure:
    """One latexdiff run over the snapshots in work, with the extra latexdiff arguments text_commands, set by the
    manuscript's engine (_typeset_with_its_engine). On success the PDF is moved to jobdir/revision.pdf and the notes to
    show after COMPARISON_NOTE are returned with the engine: no marked difference, the commands and listings whose change
    has no mark, how it was set, then up to 12 warning lines of the final engine log. Otherwise what failed, which is
    diff_failed (its text names a missing file) also when TeX lacks a file after latexdiff did. Either way a run that got
    to latexdiff leaves its log tail, after log_note, in jobdir/build.log."""
    main = spec.main.as_posix()
    head_label = spec.head[:8] + ("+scoped" if spec.scope else "")
    listings = verbatim_environments(tex_sources(work))
    encoding = source_encoding(work)
    args = [
        "--encoding=" + encoding,
        "--flatten",
        "--math-markup=off",
        "--add-to-config",
        array_setting(tex_sources(work)) + verbatim_setting(listings),
        *text_commands,
        "--label",
        spec.base[:8],
        "--label",
        head_label,
        "/work/old/" + main,
        "/work/new/" + main,
    ]
    cmd = revision_sandbox(work, spec.main.parent, "latexdiff", args)
    if isinstance(cmd, StepFailed):
        return cmd
    folders = [os.fsencode("/work/%s/%s/" % (side, spec.main.parent.as_posix())) for side in ("old", "new")]
    short_verbs = short_verb_characters(tex_sources(work))
    before = spell_snapshot_for_latexdiff(work / "old", folders[0], short_verbs, encoding)
    before |= spell_snapshot_for_latexdiff(work / "new", folders[1], short_verbs, encoding)
    ran = _in_sandbox(cmd, work, 60)
    for path, data in before.items():
        path.write_bytes(data)
    if isinstance(ran, StepFailed):
        return ran
    rc, diff, err = ran
    unmarked = unmarked_text(diff.partition(b"\\begin{document}")[2], listings)
    diff = spelled_back(diff, folders)
    log = err.decode("utf-8", errors="replace")
    keep = 8000 - len(log_note)
    missing = files_left_out(log)
    if rc != 0 or b"\\begin{document}" not in diff or missing is None:
        atomic_write(jobdir / "build.log", log_note + log[-keep:])
        return StepFailed("diff_failed")
    notes: list[str] = []
    # \DIFmodbegin stands before a listing with marked lines.
    if not re.search(rb"\\DIF(?:(?:add|del)(?:begin|\{)|modbegin)", diff.split(b"\\begin{document}", 1)[1]):
        notes.append(NO_MARKS_NOTE)
    if missing:
        notes.append(MISSING_FILES_NOTE % shown_names(missing))
    if unmarked:
        notes.append(UNMARKED_TEXT_NOTE % shown_names(unmarked))
    out = work / "new" / spec.main.parent
    (out / "pin_revision.tex").write_bytes(diff)
    made = _typeset_with_its_engine(spec, work, "Could not find" in log, time.monotonic() + timeout)
    log += made.printed
    atomic_write(jobdir / "build.log", log_note + log[-keep:])
    match made:
        case _NotTypeset(failure=failure):
            return failure
        case _Typeset(engine=engine, notes=how):
            notes += how
    # Earlier latexmk passes normally contain unresolved citations. Report the final
    # engine log only, otherwise a successful BibTeX pass looks like a broken PDF.
    final_text = engine_log(out / "pin_revision.log") or log
    warning_lines = [
        line.strip()
        for line in final_text.splitlines()
        if "Warning:" in line or "undefined" in line or "Missing character:" in line
    ]
    os.replace(out / "pin_revision.pdf", jobdir / "revision.pdf")
    return ComparisonBuilt(notes + list(dict.fromkeys(warning_lines))[:12], engine)
