"""Which TeX engine a manuscript asks for, read from its text alone: nothing of it runs.

Two places say it: an editor's engine line at the top of the main file, and the project's latexmkrc. The latter is Perl,
which only latexmk itself can read whole; here it counts as far as its plain assignments say it, and as saying nothing
otherwise. Pure.
"""

import re
from typing import Literal, TypeAlias

from limn.platform.text import split_lines

EngineName: TypeAlias = Literal["pdflatex", "xelatex", "lualatex"]

# An editor's engine line among the main file's first MAGIC_LINES lines - "% !TEX program = xelatex" (TeXShop, TeXworks,
# TeXstudio, LaTeX Workshop; "TS-program" too) - and the $pdf_mode each engine it names means. The line names the engine
# by its whole value, up to a % comment: "xelatex-dev" is not "xelatex".
MAGIC_LINES = 20
_MAGIC_PROGRAM = re.compile(r"\s*%\s*!\s*TeX\s+(?:TS-)?program\s*=(.*)", re.IGNORECASE)
_MODE_ENGINES: dict[int, EngineName] = {1: "pdflatex", 4: "lualatex", 5: "xelatex"}
MAGIC_MODES: dict[str, int] = {name: mode for mode, name in _MODE_ENGINES.items()}
# A statement of a latexmkrc that sets $pdf_mode to a number and stands by itself: not indented, as in a block.
_RC_MODE = re.compile(r"(?:^|;)[ \t]*\$pdf_mode[ \t]*=[ \t]*([0-5])[ \t]*(?=;|$)")
_RC_INDENTED = re.compile(r"[ \t]+\$pdf_mode")


def magic_pdf_mode(text: str) -> int | None:
    """The $pdf_mode the first engine line among text's first MAGIC_LINES lines names (MAGIC_MODES), or None: no such
    line, or an engine Limn does not build with."""
    for line in split_lines(text.removeprefix("\ufeff"))[:MAGIC_LINES]:
        if (found := _MAGIC_PROGRAM.match(line)) is not None:
            return MAGIC_MODES.get(found.group(1).split("%", 1)[0].strip().lower())
    return None


def rc_pdf_mode(rc: str) -> int | None:
    """The $pdf_mode a latexmkrc sets, the last one when it does so more than once. None when it sets none, or 0, or
    names the variable anywhere but in a statement of its own (in a block, a condition, an expression): which value then
    holds is for Perl to say."""
    mode = 0
    for line in split_lines(rc):
        code = line.partition("#")[0]
        if "pdf_mode" not in code:
            continue
        set_here = [m[1] for m in _RC_MODE.finditer(code)]
        if len(set_here) != code.count("pdf_mode") or _RC_INDENTED.match(code):
            return None
        mode = int(set_here[-1])
    return mode or None


def asked_engine(magic: int | None, rc: int | None, pdflatex_runs: str) -> EngineName | None:
    """The engine a manuscript asks for, chosen as its own build chooses it: the latexmkrc's $pdf_mode (rc) before the
    engine line's (magic), and for pdfLaTeX's mode the program the latexmkrc has $pdflatex run (pdflatex_runs, that
    variable's name when it says none), which may be another engine. A way through DVI is pdfLaTeX's, which reads the
    same sources. None when neither place says anything."""
    mode = rc or magic
    program = pdflatex_runs.rpartition("/")[2]
    if mode in (None, 1) and program in ("xelatex", "lualatex"):
        return "xelatex" if program == "xelatex" else "lualatex"
    return None if mode is None else _MODE_ENGINES.get(mode, "pdflatex")
