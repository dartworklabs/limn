"""What the commands and the environments of LaTeX print, by name: which of their arguments are text, and which print
something that no line of a manuscript holds."""

import re
from collections.abc import Mapping


def _names(text: str) -> frozenset[str]:
    """The names that text holds, spaces between them."""
    return frozenset(text.split())


# The letter that an accent command puts on the one it takes, and the letters that a command prints.
ACCENTS = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "=": "\u0304", ".": "\u0307",
    "H": "\u030b", "b": "\u0331", "c": "\u0327", "d": "\u0323", "k": "\u0328", "r": "\u030a", "u": "\u0306",
    "v": "\u030c", "t": "\u0361",
}  # fmt: skip
LETTERS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ",
    "phi": "ϕ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ",
    "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "ell": "ℓ", "hbar": "ℏ", "imath": "ı", "jmath": "ȷ", "aleph": "ℵ", "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ",
    "OE": "Œ", "aa": "å", "AA": "Å", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł", "i": "ı", "j": "ȷ",
}  # fmt: skip
# Those of them that go on the word they stand in.
TEXT_LETTERS = _names(
    """
    ss ae AE oe OE aa AA o O l L i j
    """
)
# Operators that print their own name.
OPERATORS = _names(
    """
    log ln lg exp sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh coth min max sup inf lim arg det
    dim ker gcd hom deg Pr limsup liminf
    """
)


def _by_name(keyed: Mapping[int, str]) -> dict[str, int]:
    """keyed, names by a number, as that number by name."""
    return {name: number for number, names in keyed.items() for name in names.split()}


# Commands whose first arguments are no text, and how many. What a command of no table here prints is unknown.
KEYS = _by_name(
    {
        1: """
        begin end label input include usepackage RequirePackage documentclass bibliographystyle pagestyle
        thispagestyle hspace vspace pagenumbering selectlanguage color setlist hypersetup
        graphicspath captionsetup sisetup lstset
        newcounter stepcounter refstepcounter newlength phantom hphantom vphantom cline cmidrule
        arrayrulecolor rowcolor cellcolor columncolor linespread tikzset pgfplotsset usetikzlibrary index
        glossary nocite addbibresource theoremstyle hypertarget textcolor colorbox rotatebox
        scalebox raisebox parbox href foreignlanguage hyperlink enlargethispage
        needspace geometry hyphenation mintinline ifthenelse IfBooleanTF IfBooleanT IfBooleanF
        IfNoValueTF IfNoValueT IfNoValueF IfValueTF IfValueT IfValueF
        """,
        2: """
        setlength addtolength setcounter addtocounter multicolumn multirow resizebox fontsize rule
        newtheorem colorlet fcolorbox settowidth import subimport includefrom subincludefrom inputfrom
        subinputfrom counterwithin numberwithin pdfbookmark
        """,
        3: """
        crefname definecolor newenvironment renewenvironment addcontentsline hyperref
        """,
        4: "NewDocumentEnvironment RenewDocumentEnvironment ProvideDocumentEnvironment DeclareDocumentEnvironment",
    }
)
# Those of them that take one argument, a text, where an option names what the others would.
KEYS_IN_OPTION = _names("hyperref")
# Commands that print something no line of the manuscript holds: a number, a citation's label, an image. None of their
# arguments is text.
PRINTS_ELSE = _names(
    """
    ref eqref pageref cref Cref autoref nameref vref cite citep citet citeyear citeauthor citealp citealt
    citeyearpar citenum parencite textcite footcite autocite supercite fullcite Cite Citet Citep Textcite
    includegraphics includepdf includesvg bibliography printbibliography gls Gls glspl Glspl acrshort acrlong
    acrfull ac Ac acp acs acl acf bibitem footnotemark cites parencites textcites subref onlinecite
    crefrange labelcref today lstinputlisting inputminted verbatiminput VerbatimInput includestandalone
    """
)
# Those of them that put in a picture: TeX sets it as one box, and knows of no word in it.
PICTURES = _names("includegraphics includepdf")
# How many arguments those take that do not take one; the last take as many as follow.
ELSE_KEYS = _by_name(
    {0: "footnotemark printbibliography today", 2: "crefrange inputminted", 99: "cites parencites textcites"}
)
# Commands that print their arguments, or nothing.
SILENT = _names(
    """
    centering raggedright raggedleft small footnotesize scriptsize tiny normalsize large Large LARGE huge Huge
    bfseries mdseries itshape slshape scshape upshape rmfamily sffamily ttfamily bf it rm sf tt em sc noindent
    indent toprule midrule bottomrule hline textbf textit texttt textrm textsf textsc textsl textup textmd
    textnormal emph text mbox hbox vbox fbox makebox framebox mathrm mathbf mathit mathsf mathtt mathcal mathbb
    mathfrak mathscr boldsymbol bm operatorname left right big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr
    Biggl Biggr middle quad qquad caption section subsection subsubsection paragraph subparagraph chapter part
    footnote footnotetext par newline linebreak nolinebreak pagebreak nopagebreak newpage clearpage
    cleardoublepage tabularnewline cr phantomsection frac dfrac tfrac cfrac bar hat tilde overline underline
    widehat widetilde vec dot ddot sqrt underbrace overbrace underset overset stackrel displaystyle textstyle
    scriptstyle nonumber notag limits nolimits hfill hfil vfill vfil smallskip medskip bigskip hrule vrule relax
    protect leavevmode strut ignorespaces unskip appendix frontmatter mainmatter backmatter title substack
    singlespacing doublespacing onehalfspacing sloppy fussy boldmath unboldmath allowbreak break penalty hskip
    vskip kern mkern mskip url path nolinkurl verb lstinline texorpdfstring makeatletter makeatother
    ignorespacesafterend endinput else or fi normalcolor FloatBarrier allowdisplaybreaks
    draw fill filldraw shade shadedraw clip useasboundingbox node coordinate
    """
)
# Commands whose argument is printed after a number, a mark or a word that TeX puts there.
NUMBERED = _names(
    """
    caption captionof subcaption part chapter section subsection subsubsection paragraph subparagraph footnote footnotetext thanks
    item author affiliation address email date abstract keywords institute subtitle subject curraddr urladdr
    publishers
    """
)
# Commands whose text TeX keeps, and prints elsewhere: under \\maketitle, in the pages' heads and feet, at the end.
KEEPS = _names(
    """
    title subtitle author date thanks affiliation affil institute institution address curraddr email ead urladdr
    keywords subject publishers dedicatory titlehead extratitle lowertitleback uppertitleback orcid
    altaffiliation correspondingauthor IEEEauthorblockN IEEEauthorblockA titlerunning authorrunning shorttitle
    shortauthors runningtitle runningauthor runninghead markboth markright lhead chead rhead lfoot cfoot rfoot
    ihead ohead ifoot ofoot fancyhead fancyfoot fancyhf
    """
)
# Commands that print what was kept.
PRINTS_KEPT = _names(
    """
    maketitle titlepage makefrontmatter maketitlepage insertmaketitle maketitlesupplementary
    twocolumn printtitle
    """
)
# Commands that part two of the texts one argument holds.
SETS_APART = _names(
    """
    and And AND thanks inst footnotemark quad qquad sep newline fnmsep fnref corref tnoteref
    """
)
# Commands whose text TeX writes to the file of a list too - a table of contents, a list of figures - and which of its
# arguments that is (0 the first).
LISTED = {
    **dict.fromkeys(_names("part chapter section subsection subsubsection paragraph subparagraph caption"), 0),
    **dict.fromkeys(_names("addpart addchap addsec"), 0),
    "captionof": 1,
    "addcontentsline": 2,
}
# Commands that print such a list, and the ending of the file TeX reads it from.
PRINTS_LIST = {
    "tableofcontents": ".toc",
    "listoffigures": ".lof",
    "listoftables": ".lot",
    "listofalgorithms": ".loa",
    "lstlistoflistings": ".lol",
    "listoflistings": ".lol",
}
LISTS = frozenset(PRINTS_LIST.values())
# Commands that define another whose text is the next group behind its name.
DEFINES = _names(
    "newcommand renewcommand providecommand DeclareRobustCommand DeclareMathOperator newcommandx def edef gdef xdef"
)
# Environments that print nothing of their own.
SILENT_ENVIRONMENTS = _names(
    """
    document figure table center flushleft flushright minipage tabular tabularx longtable array itemize
    enumerate description quote quotation adjustbox subfigure subtable wrapfigure wraptable multicols landscape
    small footnotesize scriptsize spacing threeparttable split aligned gathered cases math displaymath matrix
    pmatrix bmatrix vmatrix frame columns column tikzpicture scope titlepage
    """
)
# Environments whose text is printed away from the text they stand in.
FLOATS = _names(
    """
    figure table wrapfigure wraptable SCfigure SCtable sidewaysfigure sidewaystable marginfigure margintable
    algorithm listing floatingfigure floatingtable
    """
)
# Commands whose argument is a text of its own on the page, away from the words around the call, beside FLOATS.
LISTS_APART = _names("caption captionof subcaption footnote footnotetext")
# The arguments of an environment that are no text, by how many.
ENVIRONMENT_KEYS = _by_name(
    {
        1: "tabular array minipage longtable supertabular multicols thebibliography subfigure subtable adjustbox",
        2: "tabular* tabularx tabulary xltabular wrapfigure wraptable",
    }
)
VERBATIM = _names("verb Verb spverb lstinline url path nolinkurl")
# Environments that print their lines as they stand, and those whose lines are for a program or for no one.
LITERAL = _names(
    """
    verbatim BVerbatim LVerbatim SaveVerbatim Verbatim VerbatimOut verbatimwrite boxedverbatim verbatimtab
    listingcont lstlisting minted tcblisting tcboutputlisting dispExample dispListing codeexample LTXexample
    SideBySideExample macrocode Piton sverbatim xverbatim spverbatim numberedverbatim sageblock
    """
)
UNPRINTED = _names("comment filecontents luacode asy asydef pycode pythontexcode sagesilent verbatimSilent excludecode")

# A line that prints nothing of its own: a blank one, a comment, or one that begins or ends a display or an environment.
_BARE = re.compile(r"\s*(?:(?:\\(?:begin|end)\s*\{[^{}]*\}|\\[\[\]]|\$\$)\s*)?(?:%.*)?")


def is_bare(line: str) -> bool:
    """Whether a source line sets nothing itself: it is blank, a comment, or one end of an environment or of a display. TeX
    names such a line for all it had read whole by then, each row of an align."""
    return _BARE.fullmatch(line) is not None
