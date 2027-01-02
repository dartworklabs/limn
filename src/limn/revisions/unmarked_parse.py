"""What latexdiff changed without a mark: the commands and environments whose change the comparison has to name.

latexdiff colours running text and the arguments of the commands it knows. Any other command, and an environment it was
told to take whole, it replaces: the old one stands in a comment of its output, which TeX does not print, and the new one
between \\DIFaddbegin and \\DIFaddend, which draw nothing. The page then has the new words as if they had always been
there. unmarked_text() reads latexdiff's output for those, so that the comparison can say where to look. Formulas and
tables are left out, as the note every comparison carries speaks of them. Pure: it only reads the bytes it is given.
"""

import re
from collections.abc import Collection, Iterator

from limn.revisions.listing_parse import INLINE, LENGTH, brace_pairs

_TEXT = re.compile(r"\\DIFaddbegin(?:FL)?(?![A-Za-z])|\\DIFaddend(?:FL)?(?![A-Za-z])")
_DELETED = re.compile(r"%DIFDELCMD < (.*)")
# What opens and closes a piece that is passed over: a formula, a table, a picture; and a comment, whole.
_EDGE = re.compile(
    r"(?<!\\)%[^\n]*|\\(begin|end)\{([A-Za-z0-9-]{1,60}\*?)\}|\\\\|\\[\[\](){}$]|\$\$?|\\([A-Za-z@]+)\*?|[{}]"
)
_PASSED_OVER = re.compile(
    r"(?:equation|eqnarray|align|alignat|gather|multline|flalign|tabular|tabularx)\*?|displaymath|math|array|longtable"
    r"|tikzpicture|picture"
)
_CLOSES = {"\\[": "\\]", "\\(": "\\)", "$": "$", "$$": "$$"}
_WORD = re.compile(r"(?<![\\A-Za-z])[^\W\d_]{2,}")
# What may stand before an argument: the slides of a deck that a command holds on (\only<2->), and options.
_OPTION = re.compile(r"[ \t]*(?:<[^<>{}\n]{0,100}>[ \t]*)?(?:\[[^\[\]{}\n]{0,300}\][ \t]*)?\{")
# The environments of a deck whose argument is the title they print.
_TITLED = frozenset({"frame", "block", "alertblock", "exampleblock"})
# Commands whose arguments are names, sizes, files or code and not words of the page.
_SILENT = re.compile(
    r"begin|end|label|ref|eqref|pageref|autoref|cref|Cref|vref|nameref|cite|citep|citet|citealp|citealt|"
    r"citeauthor|citeyear|nocite|parencite|textcite|autocite|footcite|index|glossary|gls|Gls|acrshort|"
    r"acrlong|acrfull|includegraphics|includepdf|graphicspath|input|include|subfile|import|subimport|"
    r"bibliography|bibliographystyle|addbibresource|printbibliography|vspace|hspace|addvspace|setlength|"
    r"addtolength|setcounter|addtocounter|stepcounter|refstepcounter|value|rule|raisebox|color|definecolor|"
    r"colorlet|pagecolor|pagestyle|thispagestyle|pagenumbering|hypersetup|usepackage|RequirePackage|"
    r"documentclass|newcommand|renewcommand|providecommand|newenvironment|renewenvironment|newtheorem|"
    r"DeclareMathOperator|def|let|usetikzlibrary|tikzset|lstset|lstinputlisting|captionsetup|geometry|"
    r"selectlanguage|foreignlanguage|hyphenation|linespread|fontsize|fontfamily|bibitem|hypertarget|"
    r"hyperlink|phantomsection|addcontentsline|newline|linebreak|pagebreak|url|path|nolinkurl|ensuremath|"
    r"hline|cline|cmidrule|multicolumn|multirow|column|columns|usetheme|usecolortheme|setbeamertemplate|"
    r"theoremstyle|newif|today|item|setstretch|enlargethispage|markboth|markright|hskip|vskip|kern|mbox|"
    r"special|write|typeout"
)


def _added(diff: str) -> str:
    """What stands between the marks that latexdiff puts around new text, piece by piece."""
    pieces: list[str] = []
    start = -1
    for m in _TEXT.finditer(diff):
        if "begin" in m[0]:
            start = m.end()
        elif start >= 0:
            pieces.append(diff[start : m.start()])
            start = -1
    return "\n".join(pieces)


def _names(text: str, environments: Collection[str]) -> Iterator[str]:
    """The environments of the given names, and the commands and the titled environments of a deck (\\begin{frame}) with
    words in an argument, none of them marked, in a piece of latexdiff's output. One pass: an edge that never closes
    passes over the rest. A command one of whose arguments has a mark, or runs on behind this piece, is one latexdiff
    marks inside."""
    pairs = brace_pairs(text)
    until = ""  # what ends the piece being passed over
    read = 0  # where the last named command's argument ends
    for m in _EDGE.finditer(text):
        edge, environment, command = m[1], m[2], m[3]
        if until:
            if m[0] == until:
                until = ""
        elif edge == "begin" and (environment in environments or _PASSED_OVER.fullmatch(environment)):
            until = "\\end{" + environment + "}"
            if environment in environments:
                yield environment
        elif m[0] in _CLOSES:
            until = _CLOSES[m[0]]
        elif m.start() >= read and (
            (edge == "begin" and environment in _TITLED)
            or (command and not _SILENT.fullmatch(command) and not command.startswith("DIF"))
        ):
            name = m[0] if edge else "\\" + command
            at, words, marked = m.end(), False, False
            while opened := _OPTION.match(text, at):
                end = pairs.get(opened.end() - 1)
                argument = text[opened.end() : end]
                marked = marked or end is None or "\\DIF" in argument
                words = words or bool(_WORD.search(argument))
                if end is None:
                    break
                at = read = end + 1
            if name == INLINE.decode("ascii"):
                yield "\\verb"
            elif words and not marked and name != LENGTH.decode("ascii"):
                yield name


def unmarked_text(diff: bytes, environments: Collection[bytes]) -> list[str]:
    """The names of what latexdiff's output (its body, before anything is spelled back) adds or takes away without a mark:
    environments of the given names and commands with words in an argument, each once and in the order they stand, what
    was added before what was taken away. A formula and a table are passed over with all they hold."""
    text = diff.decode("utf-8", errors="replace")
    wanted = frozenset(name.decode("ascii") for name in environments)
    deleted = "\n".join(_DELETED.findall(text))
    return list(dict.fromkeys([*_names(_added(text), wanted), *_names(deleted, wanted)]))
