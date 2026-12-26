"""How latexmk is started for a document: its switches, its environment and the latexmkrc files it reads."""

import os
from pathlib import Path

from limn.builds.document_store import BuildDoc
from limn.builds.engine_ask_parse import magic_pdf_mode
from limn.builds.file_identity_queries import head_text

# latexmk's switches after the ones that choose how a PDF is made (latexmk_args); with them, part of every build's recipe
LATEXMK_SWITCHES = ("-synctex=1", "-interaction=nonstopmode", "-file-line-error")
# The switches every build ran with before the cold digest named them (cold_digest): a build with exactly these keeps
# the digest it had. Any other - another engine, a project rc's -e code, a changed LATEXMK_SWITCHES - is in the digest.
PLAIN_SWITCHES = ("-pdf", "-synctex=1", "-interaction=nonstopmode")
# What LATEXMK_SWITCHES was in the versions whose recipes hold one of the two older forms of the digest
# (cold_recipe.cold_digests).
EARLIER_SWITCHES = ("-synctex=1", "-interaction=nonstopmode")
# What runs after the rc files of a manuscript that holds its own latexmkrc (after_rc): a PDF the way that rc chose with
# $pdf_mode (4 lualatex, 5 xelatex, 2 and 3 through DVI), by the main file's engine line or pdflatex when it set no mode,
# none of the outputs that are not a PDF, as -pdf turns them off, and every output in the folder latexmk runs in under
# the main file's name: an $out_dir, $aux_dir, $out2_dir or $jobname of the rc would put the PDF, its SyncTeX and the
# recorder file where the build does not look for them.
PDF_UNLESS_CHOSEN = "unless ($pdf_mode) { $pdf_mode = %d; } $dvi_mode = $hnt_mode = $postscript_mode = $xdv_mode = 0;"
OUTPUT_HERE = "$out_dir = $aux_dir = $out2_dir = $jobname = '';"
# Only the first MAGIC_HEAD bytes of the main file are read for its engine line (magic_pdf_mode), whatever its size, and the
# latexmk switches of each $pdf_mode it can name.
MAGIC_HEAD = 64 * 1024
# -pdfxe leaves an $xdv_mode a machine's rc set, which -pdf and -pdflua turn off themselves. It is turned off in code: the
# latexmk of Debian 11 (4.70) and Ubuntu 20.04 (4.67) ends at the switch for it, -xdv-.
MODE_SWITCHES = {1: ("-pdf",), 4: ("-pdflua",), 5: ("-pdfxe", "-e", "$xdv_mode = 0;")}
# The system rc such a build runs latexmk with (latexmk_env): it reads the machine's and the manuscript's rc files as
# latexmk does, and sets the output modes back to unset between them.
ENGINE_RC_FILE = Path(__file__).with_name("limn_latexmkrc.pl")
# Where ENGINE_RC_FILE finds the server's own LATEXMKRCSYS, which it reads in that variable's place.
MACHINE_RCSYS = "LIMN_LATEXMKRCSYS"
# How wide TeX makes a line of its log and of what it prints. It breaks a longer one anywhere, 79 letters by default: a
# file's name, a line number or a message then goes on in the next line, and nothing says that it does.
LOG_WIDTH = "max_print_line"
LOG_WIDTH_WHOLE = "10000"


def _project_rc(D: BuildDoc, root: Path | None = None) -> Path | None:
    """The latexmkrc latexmk reads from the folder it runs in for D, or would in the tree root (rc_paths), or None."""
    return dict(rc_paths(D, root)).get("project")


def magic_mode(D: BuildDoc) -> int | None:
    """magic_pdf_mode of D's main file as the copy holds it before latexmk runs, or None when it cannot be read. A build
    reads it once: an rc may rewrite the copied file while latexmk runs, and the switches and the recipe must name the
    same engine."""
    text = head_text(D.out / D.main.name, MAGIC_HEAD)
    return magic_pdf_mode(text) if text is not None else None


def after_rc(mode: int) -> str:
    """The -e code for a build with a project rc: PDF_UNLESS_CHOSEN with mode for a mode the rc left unset, then
    OUTPUT_HERE."""
    return (PDF_UNLESS_CHOSEN % mode) + " " + OUTPUT_HERE


def latexmk_args(D: BuildDoc, magic: int | None, root: Path | None = None) -> tuple[str, ...]:
    """The switches latexmk runs D's build with - with root, those a build of that tree would have. latexmk reads its rc
    files (system, user, then the project's in the folder it runs in) before its switches, so -pdf undoes the engine a
    manuscript's latexmkrc chose. Without a project rc the switches are -pdf and LATEXMK_SWITCHES, as they always were -
    or -pdfxe or -pdflua when the main file's engine line (magic, as magic_mode read it) names XeLaTeX or LuaLaTeX. With
    one, after_rc's -e code takes -pdf's place, its mode for an rc that sets none from that line too, and latexmk_env has
    latexmk read its rc files through
    ENGINE_RC_FILE, so the machine's $pdf_mode never chooses the engine (a system rc with $pdf_mode = 4 would otherwise
    build every such manuscript on the machine with LuaLaTeX)."""
    mode = magic or 1
    if _project_rc(D, root) is None:
        return (*MODE_SWITCHES[mode], *LATEXMK_SWITCHES)
    return ("-e", after_rc(mode), *LATEXMK_SWITCHES)


def main_argument(name: str) -> str:
    """The main file as latexmk is told of it, from the folder it is in: its name, and one that begins with a dash behind
    a `./`, since latexmk has no `--` and would look the name up among its switches."""
    return "./" + name if name.startswith("-") else name


def earlier_args(args: tuple[str, ...]) -> tuple[str, ...]:
    """What latexmk_args would have answered in the versions that ran latexmk with EARLIER_SWITCHES, for its answer
    now."""
    return (*args[: -len(LATEXMK_SWITCHES)], *EARLIER_SWITCHES)


def latexmk_env(D: BuildDoc) -> dict[str, str]:
    """The environment latexmk runs D's build in: the server's own, with the lines of TeX's log left whole. With a project
    rc also LATEXMKRCSYS naming ENGINE_RC_FILE, and the server's LATEXMKRCSYS, if it has one, moved to MACHINE_RCSYS."""
    env = {**os.environ, LOG_WIDTH: LOG_WIDTH_WHOLE}
    if _project_rc(D) is None:
        return env
    env.pop(MACHINE_RCSYS, None)
    if "LATEXMKRCSYS" in env:
        env[MACHINE_RCSYS] = env["LATEXMKRCSYS"]
    env["LATEXMKRCSYS"] = str(ENGINE_RC_FILE)
    return env


# latexmk 4.87 (latexmk.pl, the UNIX branch): the system rc is the first that exists of these, LatexMk names first.
SYSTEM_RC_FILES = tuple(
    "%s/%s" % (folder, name)
    for name in ("LatexMk", "latexmkrc")
    for folder in ("/etc", "/opt/local/share/latexmk", "/usr/local/share/latexmk", "/usr/local/lib/latexmk")
)


def _first_existing(paths: list[str]) -> str | None:
    """The first of paths that exists and is no folder (a link to a file counts), as latexmk's
    read_first_rc_file_in_list picks it: it warns of a folder of an rc file's name and goes on."""
    return next((f for f in paths if f and os.path.exists(f) and not os.path.isdir(f)), None)


def _perl_true(value: str) -> bool:
    """Is value true as Perl tests a string: neither empty nor "0"."""
    return value not in ("", "0")


def _in_tree(D: BuildDoc, f: Path, root: Path) -> Path:
    """f, a file or folder of the build copy, as it lies in root, a tree laid out like the copy; f itself elsewhere."""
    return root / f.relative_to(D.build) if f.is_relative_to(D.build) else f


def rc_paths(D: BuildDoc, root: Path | None = None) -> list[tuple[str, Path | None]]:
    """The latexmkrc files latexmk 4.87 reads for D, in its reading order, as (role, file or None when it reads none):
    the system one ($LATEXMKRCSYS when set, else the first of SYSTEM_RC_FILES that exists), the user's (the first of
    $XDG_CONFIG_HOME/latexmk/latexmkrc and ~/.latexmkrc), and the project's in the folder it runs in (the first of
    .latexmkrc and latexmkrc) - and, as the warm copy keeps it alike, the build root's chosen the same way. The names
    come from the environment as latexmk takes them: $HOME (else $USERPROFILE; with neither, no user rc at all),
    $XDG_CONFIG_HOME as given even when empty (unset, ~/.config when that folder exists), each candidate only when
    Perl takes its folder for true (not empty, not "0"), and a relative name from the folder latexmk runs in. Which
    file is chosen is part of the digest: a file appearing ahead of the one read changes it. root is the tree the
    project's files are looked for in: the build copy, or the manuscript, whose next build would copy them."""
    env = os.environ
    root = D.build if root is None else root
    run = _in_tree(D, D.out, root)
    sysrc = env.get("LATEXMKRCSYS")
    system = _first_existing([os.path.join(run, sysrc)] if sysrc is not None else list(SYSTEM_RC_FILES))
    home = env.get("HOME", env.get("USERPROFILE", ""))
    if "XDG_CONFIG_HOME" in env:
        xdg = env["XDG_CONFIG_HOME"]
    else:
        xdg = home + "/.config" if home and os.path.isdir(os.path.join(run, home + "/.config")) else ""
    user_rc = [
        f for f, folder in ((xdg + "/latexmk/latexmkrc", xdg), (home + "/.latexmkrc", home)) if _perl_true(folder)
    ]
    user = _first_existing([os.path.join(run, f) for f in user_rc]) if home else None
    chosen: list[tuple[str, str | None]] = [("system", system), ("user", user)]
    for role, folder in (("project", run), ("root", root)):
        if role == "root" and folder == run:
            continue
        chosen.append((role, _first_existing([str(folder / ".latexmkrc"), str(folder / "latexmkrc")])))
    return [(role, Path(f) if f else None) for role, f in chosen]
