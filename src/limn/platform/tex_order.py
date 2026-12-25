"""The lines of a LaTeX manuscript in the order TeX reads them, and what each line may print.

TeX reads a file from its first line to its last, and a file named by \\input between two lines of the one that names it.
ReadingOrder lays the inputs of a build out as one row of places in that order, so that "read before" is "a smaller
place" across files. For a place it tells where the group, the formula, the environment or the call that closes there was
opened, where its paragraph starts, and the words and letters its code sets (docs/adr/0107-lines-by-reading-order.md).

No TeX is run: the code is read as written, with the text of the manuscript's own macros put in at their calls.
"""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

MACRO_DEPTH = 4  # how deep a macro's text may call other macros and still be put in
MACRO_WORDS_MAX = 400  # the words of one macro's text that are put in at a call
OPTION_LINES_MAX = 6  # the lines an option in brackets may go on for: a bracket that closes later is text
NESTED_INPUTS_MAX = 40

# An environment whose body is no code, by the name it closes with.
_LITERAL_ENV = re.compile(
    r"\\begin\{(verbatim\*?|Verbatim\*?|BVerbatim|LVerbatim|lstlisting|minted|comment|filecontents\*?)\}"
)
_LITERAL_SILENT = ("comment", "filecontents", "filecontents*")
_COMMENT = re.compile(r"(?<!\\)(?:\\\\)*(%)")
_INPUT = re.compile(
    r"\\(?:input|include|subfile|subfileinclude|InputIfFileExists)(?![A-Za-z@])\s*(?:\{([^{}]*)\}|([^\s{}\\]+))"
    r"|\\(?:sub)?(?:import|includefrom|inputfrom)\*?\s*\{([^{}]*)\}\s*\{([^{}]*)\}"
    r"|\\(bibliography|printbibliography)(?![A-Za-z@])"
)
_DEFINES = re.compile(
    r"\\(?:(?:re|provide|DeclareRobust)?newcommand|renewcommand|providecommand|DeclareRobustCommand|DeclareMathOperator)\*?\s*"
    r"(?:\{\s*\\([A-Za-z@]+)\s*\}|\\([A-Za-z@]+))\s*(?:\[[^\]]*\]\s*){0,2}(?=\{)"
    r"|\\(?:New|Renew|Provide|Declare)(?:Expandable)?DocumentCommand\s*(?:\{\s*\\([A-Za-z@]+)\s*\}|\\([A-Za-z@]+))\s*\{[^{}]*\}\s*(?=\{)"
    r"|\\[egx]?def\s*\\([A-Za-z@]+)[^{}\n]*(?=\{)"
)
# What the code is cut into. A letter with an accent command is one letter; a control word takes its star.
_TOKEN = re.compile(
    r"\\(?P<accent>[\"'`^~=.]|[Hbcdkruvt](?![A-Za-z@]))\s*(?:\{\s*\\?(?P<of>[A-Za-z])\s*\}|\\?(?P<bare>[A-Za-z])(?![A-Za-z@]*\s*\{))"
    r"|\\(?P<word>[A-Za-z@]+)\*?"
    r"|\\(?P<sign>.)"
    r"|(?P<text>[^\W_]+(?:\\-[^\W_]+)*)"
    r"|(?P<space>\s+)"
    r"|(?P<math>\$\$?)"
    r"|(?P<mark>.)",
    re.DOTALL,
)
_ACCENTS = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "=": "\u0304", ".": "\u0307",
    "H": "\u030b", "b": "\u0331", "c": "\u0327", "d": "\u0323", "k": "\u0328", "r": "\u030a", "u": "\u0306",
    "v": "\u030c", "t": "\u0361",
}  # fmt: skip
_LETTERS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ",
    "phi": "ϕ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ",
    "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "ell": "ℓ", "hbar": "ℏ", "imath": "ı", "jmath": "ȷ", "aleph": "ℵ", "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ",
    "OE": "Œ", "aa": "å", "AA": "Å", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł", "i": "ı", "j": "ȷ",
}  # fmt: skip
# Operators that print their own name.
_OPERATORS = frozenset(
    [
        "log",
        "ln",
        "lg",
        "exp",
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "arcsin",
        "arccos",
        "arctan",
        "sinh",
        "cosh",
        "tanh",
        "coth",
        "min",
        "max",
        "sup",
        "inf",
        "lim",
        "arg",
        "det",
        "dim",
        "ker",
        "gcd",
        "hom",
        "deg",
        "Pr",
        "limsup",
        "liminf",
    ]
)
# Commands whose first arguments are no text, and how many. What a command of neither table prints is unknown.
_KEYS = {
    **dict.fromkeys(
        [
            "begin",
            "end",
            "label",
            "input",
            "include",
            "usepackage",
            "RequirePackage",
            "documentclass",
            "bibliographystyle",
            "pagestyle",
            "thispagestyle",
            "hspace",
            "vspace",
            "pagenumbering",
            "selectlanguage",
            "color",
            "normalcolor",
            "setlist",
            "hypersetup",
            "graphicspath",
            "captionsetup",
            "sisetup",
            "lstset",
            "setcounter*",
            "counterwithin",
            "numberwithin",
            "allowdisplaybreaks",
            "newcounter",
            "stepcounter",
            "refstepcounter",
            "newlength",
            "phantom",
            "hphantom",
            "vphantom",
            "cline",
            "cmidrule",
            "arrayrulecolor",
            "rowcolor",
            "cellcolor",
            "columncolor",
            "linespread",
            "tikzset",
            "pgfplotsset",
            "usetikzlibrary",
            "index",
            "glossary",
            "nocite",
            "addbibresource",
            "theoremstyle",
            "hypertarget",
            "pdfbookmark",
            "textcolor",
            "colorbox",
            "rotatebox",
            "scalebox",
            "raisebox",
            "parbox",
            "href",
            "foreignlanguage",
            "hyperlink",
            "hyperref",
            "resizebox*",
            "enlargethispage",
            "needspace",
            "geometry",
            "import",
            "subimport",
            "hyphenation",
            "FloatBarrier",
            "crefname",
        ],
        1,
    ),
    **dict.fromkeys(
        [
            "setlength",
            "addtolength",
            "setcounter",
            "addtocounter",
            "multicolumn",
            "multirow",
            "resizebox",
            "fontsize",
            "rule",
            "newtheorem",
            "definecolor",
            "colorlet",
            "fcolorbox",
            "newenvironment",
            "renewenvironment",
            "addcontentsline",
            "settowidth",
        ],
        2,
    ),
    "definecolor": 3,
    "newenvironment": 3,
    "renewenvironment": 3,
    "addcontentsline": 3,
    "crefname": 3,
}
# Commands that print something no line of the manuscript holds: a number, a citation's label, an image.
_PRINTS_ELSE = frozenset(
    [
        "ref",
        "eqref",
        "pageref",
        "cref",
        "Cref",
        "autoref",
        "nameref",
        "vref",
        "cite",
        "citep",
        "citet",
        "citeyear",
        "citeauthor",
        "citealp",
        "citealt",
        "citeyearpar",
        "citenum",
        "parencite",
        "textcite",
        "footcite",
        "autocite",
        "supercite",
        "fullcite",
        "Cite",
        "Citet",
        "Citep",
        "Textcite",
        "includegraphics",
        "includepdf",
        "includesvg",
        "bibliography",
        "printbibliography",
        "gls",
        "Gls",
        "glspl",
        "Glspl",
        "acrshort",
        "acrlong",
        "acrfull",
        "ac",
        "Ac",
        "acp",
        "acs",
        "acl",
        "acf",
        "bibitem",
        "footnotemark",
        "cites",
        "parencites",
        "textcites",
        "subref",
        "onlinecite",
        "citetext",
        "crefrange",
        "labelcref",
    ]
)
_SILENT = frozenset(
    [
        "centering",
        "raggedright",
        "raggedleft",
        "small",
        "footnotesize",
        "scriptsize",
        "tiny",
        "normalsize",
        "large",
        "Large",
        "LARGE",
        "huge",
        "Huge",
        "bfseries",
        "mdseries",
        "itshape",
        "slshape",
        "scshape",
        "upshape",
        "rmfamily",
        "sffamily",
        "ttfamily",
        "bf",
        "it",
        "rm",
        "sf",
        "tt",
        "em",
        "sc",
        "noindent",
        "indent",
        "toprule",
        "midrule",
        "bottomrule",
        "hline",
        "textbf",
        "textit",
        "texttt",
        "textrm",
        "textsf",
        "textsc",
        "textsl",
        "textup",
        "textmd",
        "textnormal",
        "emph",
        "text",
        "mbox",
        "hbox",
        "vbox",
        "fbox",
        "makebox",
        "framebox",
        "mathrm",
        "mathbf",
        "mathit",
        "mathsf",
        "mathtt",
        "mathcal",
        "mathbb",
        "mathfrak",
        "mathscr",
        "boldsymbol",
        "bm",
        "operatorname",
        "left",
        "right",
        "big",
        "Big",
        "bigg",
        "Bigg",
        "bigl",
        "bigr",
        "Bigl",
        "Bigr",
        "biggl",
        "biggr",
        "Biggl",
        "Biggr",
        "middle",
        "quad",
        "qquad",
        "caption",
        "section",
        "subsection",
        "subsubsection",
        "paragraph",
        "subparagraph",
        "chapter",
        "part",
        "footnote",
        "footnotetext",
        "par",
        "newline",
        "linebreak",
        "nolinebreak",
        "pagebreak",
        "nopagebreak",
        "newpage",
        "clearpage",
        "cleardoublepage",
        "tabularnewline",
        "cr",
        "phantomsection",
        "frac",
        "dfrac",
        "tfrac",
        "cfrac",
        "bar",
        "hat",
        "tilde",
        "overline",
        "underline",
        "widehat",
        "widetilde",
        "vec",
        "dot",
        "ddot",
        "sqrt",
        "underbrace",
        "overbrace",
        "underset",
        "overset",
        "stackrel",
        "displaystyle",
        "textstyle",
        "scriptstyle",
        "nonumber",
        "notag",
        "limits",
        "nolimits",
        "hfill",
        "hfil",
        "vfill",
        "vfil",
        "smallskip",
        "medskip",
        "bigskip",
        "hrule",
        "vrule",
        "relax",
        "protect",
        "leavevmode",
        "strut",
        "ignorespaces",
        "unskip",
        "appendix",
        "maketitle@",
        "frontmatter",
        "mainmatter",
        "backmatter",
        "title",
        "substack",
        "hline",
        "cdots@",
        "limits",
        "singlespacing",
        "doublespacing",
        "onehalfspacing",
        "sloppy",
        "fussy",
        "boldmath",
        "unboldmath",
        "allowbreak",
        "break",
        "penalty",
        "hskip",
        "vskip",
        "kern",
        "mkern",
        "mskip",
        "url",
        "path",
        "nolinkurl",
        "verb",
        "lstinline",
        "texorpdfstring",
    ]
)
# Commands whose argument is printed after a number, a mark or a word that TeX puts there.
_NUMBERED = frozenset(
    [
        "caption",
        "part",
        "chapter",
        "section",
        "subsection",
        "subsubsection",
        "paragraph",
        "subparagraph",
        "footnote",
        "footnotetext",
        "thanks",
        "item",
        "author",
        "affiliation",
        "address",
        "email",
        "date",
        "abstract",
        "keywords",
    ]
)
# Commands whose text TeX writes to the file of a list too - a table of contents, a list of figures - and which of its
# arguments that is (0 the first).
_LISTED = {
    **dict.fromkeys(
        ["part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph", "caption"], 0
    ),
    **dict.fromkeys(["addpart", "addchap", "addsec"], 0),
    "captionof": 1,
    "addcontentsline": 2,
}
# Commands that print such a list, and the ending of the file TeX reads it from.
_PRINTS_LIST = {
    "tableofcontents": ".toc",
    "listoffigures": ".lof",
    "listoftables": ".lot",
    "listofalgorithms": ".loa",
    "lstlistoflistings": ".lol",
    "listoflistings": ".lol",
}
LISTS = frozenset(_PRINTS_LIST.values())
# Environments that print nothing of their own.
_SILENT_ENV = frozenset(
    [
        "document",
        "figure",
        "table",
        "center",
        "flushleft",
        "flushright",
        "minipage",
        "tabular",
        "tabularx",
        "longtable",
        "array",
        "itemize",
        "enumerate",
        "description",
        "quote",
        "quotation",
        "adjustbox",
        "subfigure",
        "subtable",
        "wrapfigure",
        "wraptable",
        "multicols",
        "landscape",
        "small",
        "footnotesize",
        "scriptsize",
        "spacing",
        "threeparttable",
        "split",
        "aligned",
        "gathered",
        "cases",
        "math",
        "displaymath",
        "matrix",
        "pmatrix",
        "bmatrix",
        "vmatrix",
        "frame",
        "tikzpicture",
        "titlepage",
    ]
)
_ENDS_OF_CODE = re.compile(r"\\end\s*\{document\}|\\endinput(?![A-Za-z@])")
_FALSE = re.compile(r"\\iffalse(?![A-Za-z@])")
_CONDITION = re.compile(r"\\(?:(if[A-Za-z@]*)|(fi|else))(?![A-Za-z@])")
_NOT_CONDITIONS = frozenset({"ifthenelse", "iff", "ifoot", "ifempty", "ifstrempty", "ifdef@", "ifstrequal", "ifbool"})


def folded(text: str) -> str:
    """text as words are compared: compatibility forms (a ligature, a bold or script letter) as plain ones, no accent (a
    formula writes it apart from its letter), no case."""
    if text.isascii():
        return text.lower()
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not "\u0300" <= c <= "\u036f")
    return unicodedata.normalize("NFKC", plain).casefold()


@dataclass(frozen=True, slots=True)
class Atoms:
    """The words, numbers and letters the code may print, in order: `texts`, folded, "" for a command that prints what no
    line holds or what is not known; `places`, the place of each, ascending; `lent`, whether it is a macro's text, put in
    at the macro's call; `where`, the atoms of each text."""

    texts: tuple[str, ...]
    places: tuple[int, ...]
    lent: tuple[bool, ...]
    where: Mapping[str, Sequence[int]]

    def between(self, first: int, last: int) -> range:
        """The atoms of the places first to last."""
        return range(bisect_left(self.places, first), bisect_right(self.places, last))


@dataclass(slots=True)
class _Texts:
    """Atoms while they are read."""

    texts: list[str] = field(default_factory=list)
    places: list[int] = field(default_factory=list)
    lent: list[bool] = field(default_factory=list)
    joins: bool = False  # whether a letter right here goes on the word before it

    def put(self, place: int, text: str, *, lent: bool = False, joined: bool = False) -> None:
        """Add what is printed at place. joined: letters, which go on the word right before them and may be gone on."""
        if joined and self.joins and self.places and self.places[-1] == place:
            self.texts[-1] += text
            return
        self.texts.append(text)
        self.places.append(place)
        self.lent.append(lent)
        self.joins = joined

    def atoms(self) -> Atoms:
        """Them as they are looked up."""
        where: dict[str, list[int]] = {}
        for atom, text in enumerate(self.texts):
            where.setdefault(text, []).append(atom)
        return Atoms(tuple(self.texts), tuple(self.places), tuple(self.lent), where)


@dataclass(slots=True)
class _Layout:
    """The places while they are laid out: of each, the input, the line, its code, and whether it stands alone (not
    followed in one run by the place after it, which is another file's that nothing names)."""

    tags: list[int] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)
    code: list[str] = field(default_factory=list)
    blank: list[bool] = field(default_factory=list)
    literal: list[bool] = field(default_factory=list)
    stretch: list[int] = field(default_factory=list)
    first: dict[tuple[int, int], int] = field(default_factory=dict)
    last: dict[tuple[int, int], int] = field(default_factory=dict)

    def put(self, tag: int, line: int, code: str, *, blank: bool, literal: bool, stretch: int) -> None:
        """Add a place."""
        at = len(self.lines)
        self.first.setdefault((tag, line), at)
        self.last[tag, line] = at
        self.tags.append(tag)
        self.lines.append(line)
        self.code.append(code)
        self.blank.append(blank)
        self.literal.append(literal)
        self.stretch.append(stretch)


@dataclass(frozen=True, slots=True)
class _Code:
    """A file's lines without what TeX does not read: comments, a false condition, what follows \\endinput."""

    lines: tuple[str, ...]
    blank: tuple[bool, ...]
    literal: tuple[bool, ...]


def _uncommented(line: str) -> str:
    """line up to its comment."""
    cut = _COMMENT.search(line)
    return line if cut is None else line[: cut.start(1)]


def _code_of(lines: Sequence[str]) -> _Code:
    """The code of a file (_Code)."""
    out: list[str] = []
    blank: list[bool] = []
    literal: list[bool] = []
    inside = ""  # the literal environment a line is in
    false = 0  # how many conditions deep a false one is
    ended = False
    for line in lines:
        if inside:
            closes = "\\end{%s}" % inside in line
            out.append(line if closes or inside not in _LITERAL_SILENT else "")
            blank.append(False)
            literal.append(not closes)
            inside = "" if closes else inside
            continue
        code = "" if ended else _uncommented(line)
        if false or _FALSE.search(code):
            code, false = _without_false(code, false)
        opens = _LITERAL_ENV.search(code)
        if opens and "\\end{%s}" % opens[1] not in code:
            inside = opens[1]
        stop = _ENDS_OF_CODE.search(code)
        if stop:
            code, ended = code[: stop.end()], True
        out.append(code)
        blank.append(not ended and not line.strip())
        literal.append(False)
    if lines and not lines[-1]:
        blank[-1] = False  # what follows the file's last line break is no line, and ends no paragraph
    return _Code(tuple(out), tuple(blank), tuple(literal))


def _without_false(code: str, depth: int) -> tuple[str, int]:
    """code without what an \\iffalse keeps from being read, and how many conditions deep the line ends in one."""
    kept: list[str] = []
    at = 0
    while True:
        if not depth:
            opens = _FALSE.search(code, at)
            if opens is None:
                kept.append(code[at:])
                return "".join(kept), 0
            kept.append(code[at : opens.start()])
            depth, at = 1, opens.end()
        step = _CONDITION.search(code, at)
        if step is None:
            return "".join(kept), depth
        at = step.end()
        if step[1]:
            depth += step[1] not in _NOT_CONDITIONS
        elif step[2] == "fi" or depth == 1:
            depth -= 1


def _tail(name: str) -> tuple[str, ...]:
    """The parts of a path as inputs are compared by: without "." parts, ".tex" left off."""
    parts = tuple(part for part in name.strip().strip('"').replace("\\", "/").split("/") if part not in ("", "."))
    if not parts:
        return ()
    return (*parts[:-1], parts[-1].removesuffix(".tex"))


@dataclass(frozen=True, slots=True)
class ReadingOrder:
    """The places of a build's inputs in the order TeX read them (reading_order). A place is a number; what no place is
    known for is None. `opened[p]` is the first place of what closes on p, `starts[p]` the first place a text can stand at
    that is in one paragraph with p's, `stretch[p]` the run of places p is in: two places compare only within one.
    `prints[p]` tells whether p's code may print anything, a sign or a mark too. `listed` are the words of its headings
    and captions, which a table of contents or a list of figures prints again, and `lists` the places of the commands that
    print one, by the ending of the file TeX reads it from."""

    tags: tuple[int, ...]
    lines: tuple[int, ...]
    stretch: tuple[int, ...]
    opened: tuple[int, ...]
    starts: tuple[int, ...]
    prints: tuple[bool, ...]
    atoms: Atoms
    listed: Atoms
    lists: Mapping[str, Sequence[int]]
    _first: Mapping[tuple[int, int], int]
    _last: Mapping[tuple[int, int], int]

    def first(self, tag: int, line: int) -> int | None:
        """The place where input tag's line starts to be read."""
        return self._first.get((tag, line))

    def last(self, tag: int, line: int) -> int | None:
        """The place where it is read to its end: after the files it names."""
        return self._last.get((tag, line))

    def named(self, places: Iterable[int]) -> tuple[tuple[int, int], ...]:
        """The input and the line of each place, each once."""
        return tuple(dict.fromkeys((self.tags[place], self.lines[place]) for place in places))

    def reader(self, tag: int, inner: int) -> int | None:
        """The line of input tag at which it read the input inner, itself or through another; None when it did not."""
        read = next((place for place, one in enumerate(self.tags) if one == inner), None)
        if read is None:
            return None
        named = next((place for place in range(read, -1, -1) if self.tags[place] == tag), None)
        if named is None or (last := self.last(tag, self.lines[named])) is None or last < read:
            return None
        return self.lines[named]


def _laid_out(codes: Mapping[int, _Code], names: Mapping[int, str]) -> _Layout:
    """The places of the inputs codes holds: the first of them and the files its lines name, each at the line that names
    it, then every input no line was found to name, a stretch of its own. A file read twice is two inputs, taken in the
    order TeX opened them."""
    layout = _Layout()
    waiting = sorted(codes)
    stretch = 0

    def named(argument: str) -> int | None:
        """The next input not laid out yet that argument names."""
        tail = _tail(argument)
        return next((tag for tag in waiting if tail and _tail(names[tag])[-len(tail) :] == tail), None)

    def put(tag: int, depth: int) -> None:
        code = codes[tag]
        for number, (text, blank, literal) in enumerate(zip(code.lines, code.blank, code.literal, strict=True), 1):
            at = 0
            for call in () if literal or depth >= NESTED_INPUTS_MAX or "\\" not in text else _INPUT.finditer(text):
                if call[5]:
                    child = next((tag for tag in waiting if names[tag].endswith(".bbl")), None)
                else:
                    child = named(f"{call[3]}/{call[4]}" if call[3] is not None else call[1] or call[2] or "")
                if child is None:
                    continue
                waiting.remove(child)
                layout.put(tag, number, text[at : call.end()], blank=False, literal=False, stretch=stretch)
                put(child, depth + 1)
                at = call.end()
            layout.put(tag, number, text[at:], blank=blank and not at, literal=literal, stretch=stretch)

    while waiting:
        put(waiting.pop(0), 0)
        stretch += 1
    _read_whole(layout)
    return layout


def _read_whole(layout: _Layout) -> None:
    """Let the line that opens a literal environment be read to that environment's end: TeX may set all of it with the
    line it began at."""
    for place, literal in enumerate(layout.literal):
        if literal and not layout.literal[place - 1]:
            end = place
            while end < len(layout.lines) and layout.literal[end]:
                end += 1
            layout.last[layout.tags[place - 1], layout.lines[place - 1]] = min(end, len(layout.lines) - 1)


def _words_in(text: str) -> list[str]:
    """The runs of letters and digits of text."""
    return [found[0] for found in _WORD.finditer(text)]


@dataclass(slots=True)
class _Call:
    """A command whose arguments may still follow: its place and name, how many of its next arguments are no text, whether
    it had one, and, for a command that defines another, how many groups are still to come with the last its text
    (`defines`, 0 for any other command) and whether its name is still to come. A definition prints nothing. `groups`: how
    many arguments in braces it had; `lists`: whether it is a macro that hands what it is given to a heading."""

    place: int
    name: str
    owed: int = 0
    argued: bool = False
    defines: int = 0
    names: bool = False
    groups: int = 0
    lists: bool = False

    @property
    def holds(self) -> bool:
        """Whether it may print something after its last argument: a number, its label, what it was given."""
        return not self.defines and (self.name in _NUMBERED or not {self.name} & (_KEYS.keys() | _SILENT | {"\\"}))


@dataclass(slots=True)
class _Open:
    """Something the code opened and has not closed: what closes it ("}", "]", "$", "$$", ")", "\\]", or an environment's
    name after "e:"), the place where it, or the call it is an argument of, began, whether it holds no text, whether it
    is set as mathematics, that call, and whether its text goes to the file of a list."""

    closes: str
    place: int
    mute: bool
    math: bool
    call: _Call | None = None
    listed: bool = False


@dataclass(frozen=True, slots=True)
class _Macro:
    """What a call of a manuscript's own macro puts in: its words, the environments it closes and leaves open, and whether
    a heading or a caption is among it."""

    words: tuple[str, ...] = ()
    closes: tuple[str, ...] = ()
    opens: tuple[str, ...] = ()
    lists: bool = False


# The arguments of an environment that are no text, by how many.
_ENV_KEYS = {
    **dict.fromkeys(
        [
            "tabular",
            "array",
            "minipage",
            "longtable",
            "supertabular",
            "multicols",
            "thebibliography",
            "subfigure",
            "subtable",
            "adjustbox",
        ],
        1,
    ),
    **dict.fromkeys(["tabular*", "tabularx", "tabulary", "xltabular", "wrapfigure", "wraptable"], 2),
}
_MATH_ENV = re.compile(
    r"(?:display)?math\*?|equation\*?|align(?:at|ed)?\*?|x+alignat\*?|gather(?:ed)?\*?|multline\*?|flalign\*?|"
    r"eqnarray\*?|split|cases|[pbvBV]?(?:small)?matrix\*?|array|IEEEeqnarray\*?|dmath\*?"
)
_ENV_NAME = re.compile(r"\s*\{\s*([^{}]*?)\s*\}")
_VERB = re.compile(r"\*?([^A-Za-z*\s{\[])(.*?)\1")
_WORD = re.compile(r"[^\W_]+")

_TEXT_LETTERS = frozenset(["ss", "ae", "AE", "oe", "OE", "aa", "AA", "o", "O", "l", "L", "i", "j"])
# Commands that define another, by how many groups follow its name: its text, after what its arguments are.
_DEFINING = {
    **dict.fromkeys(
        [
            "newcommand",
            "renewcommand",
            "providecommand",
            "DeclareRobustCommand",
            "DeclareMathOperator",
            "def",
            "edef",
            "gdef",
            "xdef",
        ],
        1,
    ),
    **dict.fromkeys(
        ["NewDocumentCommand", "RenewDocumentCommand", "ProvideDocumentCommand", "DeclareDocumentCommand"], 2
    ),
}
_LET = re.compile(r"\s*\\[A-Za-z@]+\s*=?\s*(?:\\(?:[A-Za-z@]+|.)|.)")
_BARE_NAME = re.compile(r"\s*[^\s{}\\]+")  # the file \input names without braces
_FLOAT_PLACES = re.compile(r"\[[!htbpHTBcmsul]*\]")  # where a float may go, how a box stands on its line
_OVERLAY = re.compile(r"<[\w,+.|: -]*>")  # the slides of a beamer frame an item or a text is on
_VERBATIM = frozenset({"verb", "lstinline", "url", "path", "nolinkurl"})
_OPTION_IN_MATH = frozenset({"sqrt", "\\", "xrightarrow", "xleftarrow", "begin"})


class _Reader:
    """Reads code place by place and keeps what is open: `opened`, for each place, the first place of what closes there,
    and the atoms the code prints."""

    def __init__(self, macros: Callable[[str], _Macro | None]) -> None:
        """macros answers what a command of the manuscript's own puts in, None for one it does not define."""
        self.opened: list[int] = []
        self.printed: _Texts = _Texts()
        self.listed: _Texts = _Texts()
        self.lists: dict[str, list[int]] = {}
        self.heads: bool = False  # whether a command that writes to a list was read
        self.prints: list[bool] = []
        self.closed: list[str] = []  # the environments closed here that were not opened here
        self._macros: Callable[[str], _Macro | None] = macros
        self._stack: list[_Open] = []
        self._call: _Call | None = None

    @property
    def left_open(self) -> tuple[str, ...]:
        """The environments that are still open."""
        return tuple(entry.closes[2:] for entry in self._stack if entry.closes.startswith("e:"))

    def read(self, code: str, *, blank: bool = False, literal: bool = False, below: Sequence[str] = ()) -> None:
        """Take the next place. blank: a blank line, which ends every formula and call; literal: a line printed as it is
        written; below: the code of the next lines, looked at for the end of an option."""
        place = len(self.opened)
        held = self._call
        # A command whose arguments ended the line above may have looked at this one before it printed them.
        self.opened.append(held.place if held is not None and held.holds else place)
        self.prints.append(False)
        self._part()
        if literal:
            for word in _words_in(code):
                self._print(place, folded(word))
            return
        if blank:
            self._call = None
            self._stack = [entry for entry in self._stack if not entry.closes.startswith("$")]
            return
        at = 0
        code = _exponents_first(code)
        while (token := _TOKEN.match(code, at)) is not None:
            at = self._take(token, code, place, below)

    def _take(self, token: re.Match[str], code: str, place: int, below: Sequence[str]) -> int:
        """Take one token; where reading goes on."""
        kind = token.lastgroup
        if kind == "space":
            self._part()
            return token.end()
        if kind == "word":
            return self._command(token["word"], code, token.end(), place)
        if kind == "text":
            self._print(place, folded(token["text"].replace("\\-", "")), joined=True)
            self._end_call()
        elif kind in ("of", "bare", "accent"):
            letter = (token["of"] or token["bare"]) + _ACCENTS[token["accent"]]
            self._print(place, folded(letter), joined=True)
            self._end_call()
        elif kind == "math":
            self._dollar(token["math"], place)
        elif kind == "sign":
            self._sign(token["sign"], place)
        elif self._call is not None and (overlay := _OVERLAY.match(code, token.start())) is not None:
            return overlay.end()
        else:
            self._mark(token["mark"], code, token.start(), place, below)
        return token.end()

    def _part(self) -> None:
        """Let a letter right here begin a word of its own."""
        self.printed.joins = self.listed.joins = False

    def _end_call(self) -> None:
        """What comes now is no argument: the call before it is over, but for \\def, whose text is still to come."""
        if self._call is not None and not self._call.defines:
            self._call = None

    def _print(self, place: int, text: str, *, lent: bool = False, joined: bool = False) -> None:
        """Note what is printed at place. joined: letters, which go on the word right before them and may be gone on."""
        if self._call is not None and self._call.defines:
            return
        if text and self._stack and self._stack[-1].listed:
            self.listed.put(place, text, lent=lent, joined=joined)
        if not (self._stack and self._stack[-1].mute):
            self.prints[place] = True
            self.printed.put(place, text, lent=lent, joined=joined)

    def _open(self, closes: str, place: int, *, mute: bool = False, math: bool | None = None) -> None:
        """Open something; math as around it when None."""
        above = self._stack[-1] if self._stack else None
        inherited = above is not None and above.math
        muted, listed = above is not None and above.mute, above is not None and above.listed
        self._stack.append(_Open(closes, place, mute or muted, inherited if math is None else math, listed=listed))

    def _close(self, closes: str, place: int, walls: tuple[str, ...] = ()) -> _Open | None:
        """Close the innermost thing that `closes` closes, and all it holds; None when there is none this side of walls."""
        for index in range(len(self._stack) - 1, -1, -1):
            entry = self._stack[index]
            if entry.closes == closes:
                del self._stack[index:]
                self.opened[place] = min(self.opened[place], entry.place)
                return entry
            if entry.closes.startswith(walls or ("\0",)):
                return None
        return None

    def _command(self, name: str, code: str, end: int, place: int) -> int:
        """Take a control word, whose name ends at end in code; where reading goes on."""
        if self._call is not None and self._call.defines:
            self._call.names = False
            return end
        if name == "let" and (given := _LET.match(code, end)) is not None:
            return given.end()
        if name == "input" and (given := _BARE_NAME.match(code, end)) is not None:
            return given.end()
        if name in _TEXT_LETTERS and not (self._stack and self._stack[-1].math):
            self._print(place, folded(_LETTERS[name]), joined=True)
            return end + len(code[end:]) - len(code[end:].lstrip(" "))
        self._part()
        if name in ("begin", "end"):
            named = _ENV_NAME.match(code, end)
            if named is not None:
                self._environment(name == "begin", named[1], place)
                return named.end()
        if name in _LETTERS or name in _OPERATORS:
            self._print(place, folded(_LETTERS.get(name, name)))
            self._call = None
            return end
        if name in _VERBATIM and (written := _VERB.match(code, end)) is not None:
            for word in _words_in(written[2]):
                self._print(place, folded(word))
            return written.end()
        if name in _PRINTS_ELSE:
            self._print(place, "")
            self._call = _Call(place, name, 99)
            return end
        if name in _PRINTS_LIST:
            self.lists.setdefault(_PRINTS_LIST[name], []).append(place)
        lists = name in _LISTED
        if name in _NUMBERED:
            self._print(place, "")
        elif name not in _KEYS and name not in _SILENT and name not in _DEFINING:
            lists = self._own(name, place) or lists
        self.heads = self.heads or lists
        defines = _DEFINING.get(name, 0)
        self._call = _Call(
            place, name, _KEYS.get(name, 0), defines=defines, names=defines > 0, lists=lists and name not in _LISTED
        )
        return end

    def _own(self, name: str, place: int) -> bool:
        """Put in the text of a macro of the manuscript's, or note that something unknown may be printed; whether the macro
        makes a heading."""
        macro = self._macros(name)
        if macro is None or macro == _Macro():
            self._print(place, "")
            return False
        for env in macro.closes:
            self._environment(False, env, place)
        for word in macro.words:
            self._print(place, word, lent=True)
        for env in macro.opens:
            self._environment(True, env, place)
        return macro.lists

    def _environment(self, begins: bool, name: str, place: int) -> None:
        """Take the \\begin or the \\end of an environment."""
        self._call = None
        if begins:
            math = True if _MATH_ENV.fullmatch(name) else None
            if not math and name.rstrip("*") not in _SILENT_ENV:
                self._print(place, "")  # a theorem's name and number
            self._open(f"e:{name}", place, mute=name in _LITERAL_SILENT, math=math)
            self._call = _Call(place, "begin", _ENV_KEYS.get(name, 0))
            return
        if _MATH_ENV.fullmatch(name) and name.rstrip("*") not in _SILENT_ENV:
            self._print(place, "")  # an equation's number
        if self._close(f"e:{name}", place) is None:
            self.closed.append(name)

    def _dollar(self, mark: str, place: int) -> None:
        """Take the mark of a formula in the text, $, or on display, $$. Two in a row in a text's formula end it and begin
        the next."""
        self._call = None
        self._part()
        walls = ("}", "e:")
        if mark == "$$" and self._close("$", place, walls) is not None:
            self._open("$", place, math=True)
        elif self._close(mark, place, walls) is None:
            self._open(mark, place, math=True)

    def _sign(self, sign: str, place: int) -> None:
        """Take a control symbol."""
        if sign == "/":
            return
        self._part()
        self._call = _Call(place, "\\") if sign == "\\" else None
        if sign in ("(", "["):
            self._open(")" if sign == "(" else "\\]", place, math=True)
        elif sign in (")", "]"):
            self._close(")" if sign == ")" else "\\]", place)
        elif sign == "\\" and self._stack and self._stack[-1].math:
            self._print(place, "")  # the number of the row it ends
        elif sign not in "\\ ,;:!-":
            self.prints[place] = True

    def _mark(self, mark: str, code: str, at: int, place: int, below: Sequence[str]) -> None:
        """Take a brace, a bracket, or any other character that is no letter."""
        call = self._call
        if mark == "{":
            silent = call is not None and (call.defines > 0 or call.owed > 0)
            self._open("}", place if call is None else call.place, mute=silent)
            if call is not None:
                if call.argued:
                    self._part()
                if call.lists or call.groups == _LISTED.get(call.name):
                    self._stack[-1].listed = True
                call.owed, call.argued, call.groups = max(0, call.owed - 1), True, call.groups + 1
            self._stack[-1].call, self._call = call, None
            return
        if mark == "}":
            group = self._close("}", place, ("e:",))
            call = self._call = None if group is None else group.call
            if call is not None and call.defines:
                if call.names:
                    call.names = False
                elif call.defines == 1:
                    self._call = None
                else:
                    call.defines -= 1
            return
        self._part()
        if mark == "[" and call is not None and self._is_option(call, code, at, below):
            self._open("]", call.place, mute=_is_silent_option(call.name, code, at))
            self._stack[-1].call, self._call = call, None
            if call.name in _LISTED:
                self._stack[-1].listed = True
        elif mark == "]" and (option := self._close("]", place, ("}", "e:"))) is not None:
            self._call = option.call
        else:
            self._end_call()
            self.prints[place] = self.prints[place] or (
                mark not in "&~#" and not (self._stack and self._stack[-1].mute)
            )

    def _is_option(self, call: _Call, code: str, at: int, below: Sequence[str]) -> bool:
        """Whether the bracket at `at` in code opens an option of call: one that closes before a blank line and within
        OPTION_LINES_MAX lines, and in a formula only after a command that takes one."""
        if self._stack and self._stack[-1].math and call.name not in _OPTION_IN_MATH:
            return False
        if "]" in code[at:]:
            return True
        for line in below:
            if "]" in line:
                return True
            if not line.strip():
                return False
        return False


def _is_silent_option(name: str, code: str, at: int) -> bool:
    """Whether the option in brackets at `at` in code, of the command \\name, prints nothing for sure: a class's, a short
    title, an image's size or where a float may go. A theorem's name, an axis's labels and a citation's note may print."""
    if name in _PRINTS_ELSE:
        return "cite" not in name.lower()
    known = name != "item" and name != "begin" and (name in _KEYS or name in _SILENT or name == "\\")
    return known or _FLOAT_PLACES.match(code, at) is not None


def _argument_end(code: str, at: int) -> int | None:
    """Where the argument that begins at `at` in code ends: a group, a command or one character; None when it does not end
    in code."""
    at += len(code[at:]) - len(code[at:].lstrip())
    if at >= len(code):
        return None
    if code[at] != "{":
        command = re.compile(r"\\(?:[A-Za-z@]+|.)").match(code, at)
        return at + 1 if command is None else command.end()
    depth = 0
    for m in re.compile(r"\\.|[{}]").finditer(code, at):
        depth += (m[0] == "{") - (m[0] == "}")
        if not depth:
            return m.end()
    return None


def _exponents_first(code: str) -> str:
    """code with the exponent of a letter before its index: TeX prints them in this order, whichever is written first."""
    at = code.find("_") if "^" in code else -1
    while at >= 0:
        index_end = _argument_end(code, at + 1)
        if index_end is None:
            break
        gap = len(code[index_end:]) - len(code[index_end:].lstrip())
        power = index_end + gap
        if code[power : power + 1] == "^" and (power_end := _argument_end(code, power + 1)) is not None:
            code = code[:at] + code[power:power_end] + code[at:index_end] + code[power_end:]
        at = code.find("_", at + 1)
    return code


class _Macros:
    """The manuscript's own macros by name, and what a call of each puts in (_Macro), worked out when first asked."""

    def __init__(self, codes: Sequence[_Code]) -> None:
        """codes: the files that may define them; of two definitions of a name the last one read is taken."""
        self._bodies: dict[str, str] = {}
        self._known: dict[str, _Macro | None] = {}
        self._depth: int = 0
        for code in codes:
            text = "\n".join("" if literal else line for line, literal in zip(code.lines, code.literal, strict=True))
            for found in _DEFINES.finditer(text):
                name = next(group for group in found.groups() if group)
                self._bodies[name] = _braced(text, found.end())

    def __call__(self, name: str) -> _Macro | None:
        """What a call of \\name puts in, None when the manuscript does not define it or it calls others too deep."""
        if name in self._known:
            return self._known[name]
        body = self._bodies.get(name)
        if body is None or self._depth >= MACRO_DEPTH:
            return None
        self._known[name] = None  # a macro that calls itself puts in nothing more
        self._depth += 1
        reader = _Reader(self)
        reader.read(re.sub(r"#+\d", " ", body))
        self._depth -= 1
        words = tuple(text for text in reader.printed.texts if text)
        known = _Macro(words[:MACRO_WORDS_MAX], tuple(reader.closed), reader.left_open, reader.heads)
        self._known[name] = known
        return known


def _braced(text: str, start: int) -> str:
    """What the group that opens at start in text holds, a line break in it as a space; "" when it never closes."""
    depth = 0
    for m in re.compile(r"\\.|[{}]", re.DOTALL).finditer(text, start):
        if m[0] == "{":
            depth += 1
        elif m[0] == "}":
            depth -= 1
            if not depth:
                return text[start + 1 : m.start()].replace("\n", " ")
    return ""


def _starts(layout: _Layout, opened: Sequence[int]) -> list[int]:
    """For each place, the first place a text can stand at that is in one paragraph with a text there: up to the blank
    line above, passing over what closes on the way whole. For a blank line, which ends a paragraph, that paragraph's."""
    starts: list[int] = []
    for place, blank in enumerate(layout.blank):
        above = place > 0 and layout.stretch[place - 1] == layout.stretch[place]
        if opened[place] < place:
            starts.append(starts[opened[place]])
        elif above and (blank or not layout.blank[place - 1]):
            starts.append(starts[place - 1])
        else:
            starts.append(place)
    return starts


def reading_order(names: Mapping[int, str], read: Callable[[str], Sequence[str] | None]) -> ReadingOrder:
    """The reading order of a build whose inputs, by the number TeX gave each as it opened them, are names; read answers a
    file's lines as that build read them, None for a file that is not the manuscript's own (a class, a font)."""
    files = {tag: _code_of(lines) for tag, name in names.items() if (lines := read(name)) is not None}
    set_here = {tag: code for tag, code in files.items() if not names[tag].endswith((".sty", ".cls", ".clo", ".def"))}
    layout = _laid_out(set_here, names)
    reader = _Reader(_Macros([files[tag] for tag in sorted(files)]))
    for place, code in enumerate(layout.code):
        below = layout.code[place + 1 : place + OPTION_LINES_MAX]
        reader.read(code, blank=layout.blank[place], literal=layout.literal[place], below=below)
    return ReadingOrder(
        tags=tuple(layout.tags),
        lines=tuple(layout.lines),
        stretch=tuple(layout.stretch),
        opened=tuple(reader.opened),
        starts=tuple(_starts(layout, reader.opened)),
        prints=tuple(reader.prints),
        atoms=reader.printed.atoms(),
        listed=reader.listed.atoms(),
        lists=reader.lists,
        _first=layout.first,
        _last=layout.last,
    )
