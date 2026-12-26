"""Which files are a document's history: the repository that holds it and the Git pathspec of its manuscript text,
without dot-named parts, the state folder and another document's main file. A document's files are named where the run
registered them, never where a symlink leads now."""

import os
import re
import stat
import subprocess
import unicodedata
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from limn.platform.files import NO_STATE_NAMES, StateNames, state_names
from limn.platform.git import GIT_TIMEOUT, git, run_git
from limn.platform.text import same_name
from limn.revisions.git_service import read_git
from limn.revisions.refusal_values import RepositoryUnreadable, TooManyFiles
from limn.runtime.documents import RunPaths

HISTORY_PATHS_MAX = 200  # files a figure document's history names one by one; a document with more has none
STATE_FOLDER_FILES_MAX = 16 * 1024 * 1024  # bytes of file names read for the names of a committed state folder


class RevisionDoc(Protocol):
    """A document as the revision services read it (server.Doc)."""

    @property
    def key(self) -> str:
        """The document key; a pin belongs to one document."""
        ...

    @property
    def shows_revisions(self) -> bool:
        """Whether it has a manuscript history to show (limn.runtime.documents.Doc.shows_revisions); a view-only PDF has none."""
        ...

    @property
    def builds_from_source(self) -> bool:
        """Whether latexmk builds it (limn.runtime.documents.Doc.builds_from_source): only such a document has a
        comparison PDF; a figure document's changes are its pages overlaid in the viewer, a Markdown or text document's
        its source diff alone."""
        ...

    @property
    def numbers_paragraphs(self) -> bool:
        """Whether its lines are the paragraphs of a HWP or Word file (limn.runtime.documents.Doc.numbers_paragraphs): its
        changes are compared through them (paragraph_change), and it has no comparison PDF though a build draws it."""
        ...

    @property
    def src(self) -> Path:
        """The build root - the folder copied for a build, and the root of a comparison's snapshots."""
        ...

    @property
    def main(self) -> Path:
        """The main .tex; its folder scopes the history."""
        ...

    @property
    def registered_src(self) -> Path:
        """src as the run registered it (limn.runtime.documents.Doc.registered_src): resolved at startup, never again."""
        ...

    @property
    def registered_main(self) -> Path:
        """main as the run registered it (limn.runtime.documents.Doc.registered_main): resolved at startup, never
        again."""
        ...

    @property
    def registered_manuscript(self) -> Path:
        """The manuscript root as the run registered it (limn.runtime.documents.Doc.registered_manuscript): resolved at
        startup, never again; dot-named parts are judged below it (dot_named_document)."""
        ...

    @property
    def paths(self) -> RunPaths:
        """The instance's run paths; its state folder is never the manuscript, inside it either (state_folders)."""
        ...

    @property
    def dir(self) -> Path:
        """The document's state folder; comparisons are cached under its revisions/."""
        ...


def glob_literal(text: str) -> str:
    """text with every character a Git :(glob) pattern reads as a wildcard (*, ?, [, ] and the escape \\ itself)
    escaped, so a folder named paper[1] matches only itself, never paper1. Pure."""
    return re.sub(r"([*?\[\]\\])", r"\\\1", text)


def dot_named(rel: str) -> bool:
    """Whether the POSIX path rel (relative to a document's folder, or to the manuscript root) has a part whose name
    starts with '.': the manuscript tree's rule (limn.platform.files.tree_part), which no case folding changes, so
    .Private is one as .private is. A "." part names the folder itself, not a name: "." is no dot-named path. Pure."""
    return any(part.startswith(".") for part in rel.split("/") if part not in ("", "."))


def dot_named_document(D: RevisionDoc) -> bool:
    """Whether document D, as registered, lies under a dot-named part of the manuscript: its folder (registered_src) or
    its main file (registered_main) - and so any folder on the way to either - has a part below D.registered_manuscript
    whose name starts with '.' (the manuscript tree's rule, limn.platform.files.tree_part). Startup refuses such a
    document (limn.administration.serve_documents.DocDotNamed), so only one made past it is one; it has no history,
    source diff or comparison, as nothing under such a part is the manuscript. A path outside the manuscript root is not
    judged here. Pure."""
    for path in (D.registered_src, D.registered_main):
        try:
            parts = path.relative_to(D.registered_manuscript).parts
        except ValueError:
            continue
        if any(part.startswith(".") for part in parts):
            return True
    return False


def dot_excludes(prefix: str) -> list[str]:
    """The two exclude pathspecs that leave every file under a dot-named part below the folder prefix (relative to the
    repository, "" or ending in '/') out of a history: dot-named files and every file under a dot-named folder. Pure."""
    at = glob_literal(prefix)
    return [":(exclude,glob)%s**/.*" % at, ":(exclude,glob)%s**/.*/**" % at]


def state_folders(D: RevisionDoc, repo: Path) -> StateNames:
    """The names, relative to repo, a commit may hold the instance's state folder under when it stands inside the
    manuscript (limn.platform.files.state_names): never manuscript, committed or not, so no history, source diff or
    snapshot reads a file of it. None for a state folder elsewhere (the default) or outside repo."""
    root = D.registered_manuscript
    found = state_names(root, D.paths.state)
    held = [root / name for name in found.names]
    names = tuple(path.relative_to(repo).as_posix() for path in held if path.is_relative_to(repo) and path != repo)
    return StateNames(names, found.any_case) if names else NO_STATE_NAMES


def state_excludes(repo: Path, folders: StateNames) -> list[str]:
    """The exclude pathspecs that leave the state folder (state_folders) and every file in it out of a history of repo:
    the folder's names here, and each name a commit of HEAD's history holds it under, as folders tells it, spelled as
    that commit does (_committed_names). When git does not list those, every name that may be one (_like_name).
    Nothing is asked of git for a state folder elsewhere."""
    if not folders.names:
        return []
    rc, out, _ = git(["rev-parse", "--verify", "-q", "HEAD"], repo)
    committed = _committed_names(repo, out.strip(), folders) if rc == 0 else None
    if committed is None:
        _committed_names.cache_clear()  # a git that failed once is asked again
        return [":(%s)%s" % (magic, like) for magic, like in _like_name(folders, "exclude,glob")]
    # A character past ASCII is escaped, or git on macOS would compose what a commit spells decomposed.
    names = dict.fromkeys((*folders.names, *committed))
    literal = [re.sub(r"([^\x00-\x7f])", r"\\\1", glob_literal(name)) for name in names]
    return [":(exclude,glob)" + name + below for name in literal for below in ("", "/**")]


@lru_cache(maxsize=8)
def _committed_names(repo: Path, head: str, folders: StateNames) -> tuple[str, ...] | None:
    """The names under which the commits of head's history hold the state folder (StateNames.folder_of), each once; None
    when git fails or passes a bound. Every commit is read, those of merged lines too, against each parent. A history
    is read once per HEAD."""
    cmd = ["log", "--full-history", "--diff-merges=separate", "--root", "--no-renames", "--no-show-signature"]
    cmd += ["--format=", "--name-only", "-z", head, "--"]
    cmd += [":(%s)%s" % (magic, like) for magic, like in _like_name(folders, "glob")]
    listed = read_git(cmd, repo, GIT_TIMEOUT, STATE_FOLDER_FILES_MAX)
    if listed is None:
        return None
    found = (folders.folder_of(name.decode("utf-8", "surrogateescape")) for name in set(listed.split(b"\0")))
    return tuple(sorted({name for name in found if name is not None}))


def _like_name(folders: StateNames, magic: str) -> list[tuple[str, str]]:
    """Pathspecs, as (magic words, pattern), that match every spelling of the state folder's names, and other names too:
    anything stands for the characters past ASCII, whose composition and letter case git does not compare. Pure."""
    if folders.any_case:
        magic += ",icase"
    likes = [re.sub(r"[^\x00-\x7f]+", "*", glob_literal(unicodedata.normalize("NFC", n))) for n in folders.names]
    return [(magic, like + below) for like in dict.fromkeys(likes) for below in ("", "/**")]


def repo_files(repo: Path, files: Sequence[Path]) -> list[str]:
    """files (absolute paths) relative to repo as POSIX paths, each once, in order; a file that is not inside repo, or
    is repo itself, is left out. Lexical: the paths are compared as given, so callers pass resolved folders. Pure."""
    rels: dict[str, None] = {}
    for f in files:
        try:
            rel = f.relative_to(repo).as_posix()
        except ValueError:
            continue
        if rel != ".":
            rels.setdefault(rel)
    return list(rels)


def files_pathspec(rels: Sequence[str]) -> list[str]:
    """Git pathspecs that match exactly the files rels (relative to the repository, repo_files): each as a :(literal)
    path, then an exclude of everything below each name (:(exclude,literal)<path>/), as a literal path also matches what
    lies below it in a commit that held that name as a folder (notes/plan.md/old.txt for notes/plan.md). Pure."""
    return [":(literal)" + rel for rel in rels] + [":(exclude,literal)%s/" % rel for rel in rels]


def revision_scope(
    D: RevisionDoc, files: Sequence[Path] | None = None, apart: Sequence[Path] = ()
) -> tuple[Path, list[str]] | TooManyFiles | RepositoryUnreadable | None:
    """Returns the repository and Git pathspec of document D's history, or None for a document without revisions (not
    D.shows_revisions), a main file outside its build root, or a folder outside Git; RepositoryUnreadable for a folder in
    a repository git does not open (unopened_repo); TooManyFiles for files that are more than HISTORY_PATHS_MAX.

    files None: a LaTeX document - just the manuscript text inside the chosen main .tex's folder. D.src is the
    build-copy scope, so multiple documents can share the same root. The change history must be filtered to
    D.main.parent, or commits from the body, highlights, and cover letter get mixed together. apart are the files of
    that folder that are another LaTeX document's alone (RevisionContext.history_apart: the main file of a document
    whose main file shares the folder, unless D's build on screen read it), as absolute paths below the folder D was
    registered with: each is left out by its literal path, so a commit that changed nothing else of the folder is not
    D's, and one that changed more shows the rest. A path outside the repository names nothing. Only a LaTeX document
    is given any; with files, apart is not read.
    files given: a figure, a Markdown or a text document - exactly those files (RevisionBuildQueries.history_files: a
    figure document's map, the PDF the map names and the map's scripts and shared components; a Markdown or text
    document's own file), found from the repository holding D.src (_files_scope): no file below one of their names and
    none of the folder's other files - a document with more than HISTORY_PATHS_MAX of them has no history
    (TooManyFiles) rather than one widened to its folder. The suffix pathspec above never names a Markdown file or a
    text file other than .bib, .sty, .cls and .bst, so a LaTeX document and a Markdown or text document in one folder
    keep apart histories; a .bib text document's commits are the LaTeX document's too. Neither names anything under a
    dot-named part below the document's folder (dot_excludes) or in a state folder inside the manuscript
    (state_folders), and the folder's own name is matched literally (glob_literal). A document that itself lies under a dot-named part of the manuscript - its folder,
    its main file or a folder between them and the manuscript root (dot_named_document) - has none."""
    if not D.shows_revisions or dot_named_document(D):
        return None
    if files is not None:
        return _files_scope(D, files)
    root = D.registered_main.parent
    try:
        root.relative_to(D.registered_src)
    except ValueError:
        return None
    repo = registered_repo(root)
    if repo is None:
        return unopened_repo(root)
    try:
        prefix = root.relative_to(repo).as_posix()
    except ValueError:
        return None
    prefix = "" if prefix == "." else prefix + "/"
    at = glob_literal(prefix)  # the folder is a name, not a pattern: paper[1]/ must not match paper1/
    # Without the glob magic a * stands for / too, so one pattern has the files of the folder and of those below it. git
    # compares every pattern with every name a commit's folders hold: on a long history that is nearly all of its time,
    # and a pattern with one * at the start of the name is the one it compares fastest.
    paths = [":(top)%s*.%s" % (at, ext) for ext in ("tex", "bib", "sty", "cls", "bst")]
    paths += [":(exclude,literal)" + rel for rel in repo_files(repo, apart)]
    # Nothing under a dot-named part is the manuscript (limn.platform.files.tree_part; the build copy skips dot folders,
    # limn.builds.source_list_queries._excluded_dir), so a committed .private/notes.tex or .old.bib is no document's history.
    # Neither is a committed state folder: it is no part of the tree or of the build copy.
    return repo, paths + dot_excludes(prefix) + state_excludes(repo, state_folders(D, repo))


def _files_scope(
    D: RevisionDoc, files: Sequence[Path]
) -> tuple[Path, list[str]] | TooManyFiles | RepositoryUnreadable | None:
    """The repository holding figure, Markdown or text document D's folder (registered_repo) and files as its
    pathspec (repo_files, files_pathspec); None when the folder is not in a Git repository or none of the files lies in
    it, RepositoryUnreadable when git does not open that repository (unopened_repo), TooManyFiles when more than HISTORY_PATHS_MAX do (the git command line stays short, and the files are never
    named by their folder instead: it holds files that are not the document's).

    Each file is named by the path it was registered with (registered_file), never by where its folder leads now: a
    document whose folder was reached through a symlink when the run started (macOS's /var -> /private/var) keeps its
    whole history, as a LaTeX document does, and a folder replaced by a symlink after that - to a dot-named folder or to
    another repository - does not make another file's history the document's. A file under a dot-named part below the
    folder is never named (registered_file), and the pathspec ends with dot_excludes and state_excludes; what lies below
    a named file in a commit that held its name as a folder is excluded too (files_pathspec)."""
    repo = registered_repo(D.registered_src)
    if repo is None:
        return unopened_repo(D.registered_src)
    try:
        prefix = D.registered_src.relative_to(repo).as_posix()
    except ValueError:
        return None
    rels = repo_files(repo, [p for p in (registered_file(D, f) for f in files) if p is not None])
    if not rels:
        return None
    if len(rels) > HISTORY_PATHS_MAX:
        return TooManyFiles()
    left_out = dot_excludes("" if prefix == "." else prefix + "/") + state_excludes(repo, state_folders(D, repo))
    return repo, files_pathspec(rels) + left_out


def _unlinked_prefix(folder: Path) -> Path:
    """The deepest folder on the way from the file system root down to folder (absolute) that is reached without
    passing a symlink: folder itself while each of its folders is a directory and none is a link, else the last folder
    before the first one that is a link, is missing or is not a directory. Reads metadata only (lstat)."""
    at = Path(folder.anchor)
    for part in folder.relative_to(folder.anchor).parts:
        step = at / part
        try:
            if not stat.S_ISDIR(os.lstat(step).st_mode):  # lstat: a symlink is a link here, never what it points at
                break
        except OSError:
            break
        at = step
    return at


def registered_repo(folder: Path) -> Path | None:
    """The top level of the Git repository holding folder - a document's folder as it was registered
    (Doc.registered_src, or its main file's folder) - resolved, as git answers it; None outside Git.

    git is asked from the deepest part of folder reached without passing a symlink (_unlinked_prefix). A registered
    folder has no symlink in it (it was resolved at startup), so this is the folder itself until one of its folders is
    replaced by a link; then git is asked from the folder above that link, and the document's files keep the
    repository-relative paths they were registered with, whatever the link points at - a dot-named folder of the same
    repository, or another repository."""
    start = _unlinked_prefix(folder)
    rc, top, _ = git(["-C", str(start), "rev-parse", "--show-toplevel"], start)
    if rc != 0 or not top.strip():
        return None
    found = Path(top.removesuffix("\n")).resolve()  # and no more: a folder's name may end in a space
    # git on macOS spells the path composed; the documents' files are named below the folder as startup resolved it.
    return next((at for at in (start, *start.parents) if same_name(str(at), str(found))), found)


def unopened_repo(folder: Path) -> RepositoryUnreadable | None:
    """What it means that git names no repository for folder (registered_repo): None when git looked and found none, a
    .git it does not take for a repository included; RepositoryUnreadable when it found one and did not open it. A git
    that does not run at all has found none only where the disk holds no .git."""
    start = _unlinked_prefix(folder)
    try:
        # In the C locale git ends with these words for one reason only; ": <path>" in place of the bracket is a linked
        # worktree or a submodule whose repository is gone.
        said = run_git(["-C", str(start), "rev-parse", "--show-toplevel"], start, GIT_TIMEOUT, {"LC_ALL": "C"}).stderr
        found = "not a git repository (or any" not in said
    except (OSError, subprocess.TimeoutExpired):
        found = any(os.path.lexists(at / ".git") for at in (start, *start.parents))
    return RepositoryUnreadable() if found else None


def registered_file(D: RevisionDoc, f: Path) -> Path | None:
    """File f of document D - one RevisionBuildQueries.history_files names, or a pin's file or recorded change as the
    pin owner places it (revision_pin_scope) - in its registered form: D.registered_main for D.main; a path below D.src
    as the same path below D.registered_src (normalised, so a '..' never leaves the folder); a path already below
    D.registered_src (one the build owner placed there, as limn.builds.queries.history_pdf does) as it is. None for any
    other path, and for one with a dot-named part below D.registered_src (dot_named) - D's own main too, as the history
    pathspec leaves it out (dot_excludes). Lexical: resolves nothing, so no symlink below the registered folder decides
    which file is named. Pure."""
    if f == D.main:
        named = D.registered_main
    else:
        for base in (D.src, D.registered_src):
            try:
                rel = os.path.normpath(f.relative_to(base).as_posix())
            except ValueError:
                continue
            if rel == ".." or rel.startswith("../"):
                return None
            named = D.registered_src if rel == "." else D.registered_src / rel
            break
        else:
            return None
    try:
        below = named.relative_to(D.registered_src).as_posix()
    except ValueError:
        return named  # a main registered outside its folder: judged where it was registered, not here
    return None if below != "." and dot_named(below) else named


def literal_path(paths: Sequence[str]) -> str | None:
    """The one repository-relative path a single-file history pathspec names (_files_scope over one file: one
    ':(literal)<rel>' include, then excludes only - files_pathspec, dot_excludes), or None for any other pathspec
    (several files, none, a LaTeX document's patterns). Pure."""
    named = [p[len(":(literal)") :] for p in paths if p.startswith(":(literal)")]
    return named[0] if len(named) == 1 and named[0] not in ("", ".") else None
