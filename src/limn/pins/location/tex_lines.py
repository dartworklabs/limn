"""What one line of TeX source prints - its comment, commands, arguments, options and keys taken off - for the rules
that place a drag in a manuscript. Everything here takes strings and returns values: no files, clock or module state."""

import re
from collections.abc import Sequence

from limn.platform.text import without_mark

ENV_TOK_RE = re.compile(r"\\(begin|end)\{([^{}]+)\}")
# A LaTeX command's name (\item, \textbf, \nrfbox): it prints no word, so a line's words are read without it.
COMMAND_RE = re.compile(r"\\[A-Za-z@]+")


def norm(line: str) -> str:
    """The line with runs of whitespace collapsed to one space, the ends trimmed and the byte order mark of a file's
    first line left out - the form anchors compare."""
    return " ".join(without_mark(line).split())


def is_comment(line: str, marker: str = "%") -> bool:
    """True for a whole-line comment: the first non-blank character, after a file's byte order mark, is marker (a LaTeX
    % by default)."""
    return without_mark(line).lstrip().startswith(marker)


def strip_comment(line: str) -> str:
    """The line without its trailing LaTeX comment. A \\% is printed and stays; the % after a \\\\, which ends a row or a
    line, starts a comment."""
    return re.sub(r"(?<!\\)((?:\\\\)*)%.*", r"\1", line) if "%" in line else line


WITHOUT_TEXT_RE = re.compile(r"\s*(\\end\{[^{}]*\}\W*)?")  # blank, or the end of an environment
# What prints no word of its own on a source line: an environment's \begin{name} or \end{name} (ENV_TOK_RE), the keys
# a reference, citation or bibliography command names and the file a command reads, however they are spelled
# (KEY_COMMAND_RE: \label{pipeline}, \cite{doe}, \includegraphics{response}), any other key or path argument - a
# colon, a slash or a file extension in one unspaced word ({fig:concept}, {figures/a}, {a.pdf}, {.4\linewidth}; not
# {Overview.}) - and a command's name (COMMAND_RE). drop_closing_lines reads a line without them.
KEY_ARG_RE = re.compile(r"\{[^{}\s]*(?::|/|\.[A-Za-z0-9])[^{}\s]*\}")
# An escaped character (\{, \%, \\), which opens and closes no group.
ESCAPE = r"\\[\s\S]"


def nested_braces(depth: int) -> str:
    """A pattern for a group in braces with groups nested in it up to depth levels deep, escaped braces (ESCAPE) opening
    and closing none. depth is at least 1."""
    group = r"\{(?:[^{}\\]|" + ESCAPE + r")*\}"
    for _ in range(depth - 1):
        group = r"\{(?:[^{}\\]|" + ESCAPE + "|" + group + r")*\}"
    return group


# An argument's contents in braces and an option's in brackets, with groups nested in them up to six levels deep
# ({Calibration with \mbox{\texttt{config.yaml}}}, [{\emph{Logarithmic scale}}], [title={A [b] c}], [{using \{}],
# [see {\emph{\textbf{\textit{note}}}}]).
BRACES = nested_braces(6)
BRACKETS = r"\[(?:[^\[\]{}\\]|" + ESCAPE + "|" + BRACES + r")*\]"
# A multiple citation's note in parentheses, with groups in it that may hold parentheses (\parencites(see {(online)})()).
PARENS = r"\((?:[^(){}\\]|" + ESCAPE + "|" + BRACES + r")*\)"
# The space TeX skips before a command's option: spaces and one line end (\includegraphics [scale=.7]); a blank line
# ends the paragraph instead. An option on the next line is read with UNSURE_RE.
GAP = r"[ \t]*(?:\n[ \t]*)?"
# A reference, citation, bibliography or file command with its options and the keys or file it names
# (unkeyed): \label{pipeline}, \subref{a}, \cite[p.~3]{doe}, \parencites(see)(){smith}{jones}, \bibitem{doe},
# \includegraphics{\detokenize{a b.pdf}}. \citetext prints its argument, so it is text.
KEYED = (
    r"label|ref|eqref|pageref|autoref|cref|Cref|nameref|vref|subref|labelcref|cpageref|bibitem"
    r"|(?!citetext(?![A-Za-z@]))[A-Za-z]*cite[A-Za-z]*|includegraphics|input|include|bibliography"
)
KEY_COMMAND_RE = re.compile(
    r"\\(?:[A-Za-z]*cites\*?(?:" + GAP + PARENS + r")*(?:(?:" + GAP + BRACKETS + r")*" + GAP + BRACES + r")+"
    r"|(?:" + KEYED + r")\*?(?:" + GAP + BRACKETS + r")*\s*" + BRACES + r")"
)
# A note in parentheses, an option or a braced argument, read in turn along a command (unkeyed).
ARGUMENT_RE = re.compile(PARENS + "|" + BRACKETS + "|" + BRACES)
# Commands after which a bracket prints ({\small [scale]}, \ldots [n], \left[a, b\right], A\xrightarrow[\text{heat}]{k}
# B): size, shape and family declarations, alignment, spacing, math delimiters, a few symbols, which take no option,
# and the extensible arrows, which print theirs under the arrow.
NO_OPTION = (
    r"tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge|bfseries|mdseries|itshape|slshape"
    r"|scshape|upshape|rmfamily|sffamily|ttfamily|normalfont|selectfont|em|bf|it|tt|rm|sf|sc|sl|centering|raggedright"
    r"|raggedleft|noindent|indent|par|newline|quad|qquad|enspace|enskip|thinspace|negthinspace|hfill|vfill|smallskip"
    r"|medskip|bigskip|ldots|dots|LaTeX|TeX|today|relax|left|right|middle|big|Big|bigg|Bigg|bigl|bigr|Bigl|Bigr|biggl"
    r"|biggr|Biggl|Biggr"
    r"|x[A-Za-z]*(?:arrow|harpoon[a-z]*|mapsto|equal)"
)
# The options in brackets after an environment's \begin{name} or a command's name, and the one after a line break,
# across the space TeX skips (GAP): \begin{figure}[h!], \includegraphics [scale=.7], \\[2pt]. They set how it typesets
# and print nothing of their own (strip_options). A bracket elsewhere is printed text: in prose ("errors [interquartile
# range]", \\[1ex] [a]), after a command that takes no option (NO_OPTION: {\small [scale]}), an item's label
# (\item[white]) and a citation's note (\cite[p.~3], \parencite[see][]). A bibliography label (\bibitem[Doe]) may print
# (UNSURE_RE). An escaped \[ opens displayed math.
OPTION_RE = re.compile(
    r"(\\begin\{[^{}]*\}|\\(?!(?:item|bibitem|[A-Za-z]*cite[A-Za-z]*|" + NO_OPTION + r")(?![A-Za-z@]))[A-Za-z@]+\*?)"
    r"(?:" + GAP + BRACKETS + r")+|(\\\\\*?)" + GAP + BRACKETS
)
# What may print nothing, so it accounts for no word of another line, though the line holding it may print it
# (sure_words): a bibliography label, which LaTeX's standard style prints and natbib's author-year style does not
# (\bibitem[IPCC(2021)]), and a bracket starting a line, which may be the option of a command on the line above
# (\includegraphics / [scale=.7]{a.pdf}, \caption% / [Short]{Long}). Either half of a label or option broken over two
# lines may print nothing as well (broken_halves).
UNSURE_RE = re.compile(r"(\\bibitem\*?)" + GAP + BRACKETS + r"|^[ \t]*" + BRACKETS, re.MULTILINE)
# A bracket that may open a label or option, with what opens it: an environment's \begin{name}, a command's name or a
# line break before it, across spaces and tabs, or the line's start. After a command that takes no option (NO_OPTION:
# \noindent [Earlier) a bracket is printed text.
OPENER_RE = re.compile(
    r"(?:\\(?:begin\{[^{}]*\}|(?!(?:" + NO_OPTION + r")(?![A-Za-z@]))[A-Za-z@]+\*?|\\\*?)[ \t]*|^[ \t]*)\["
)
# Math closed on the line it opens on ($x$, \(x\in(0,1]\)), whose brackets close nothing; an escaped \$ in it closes none.
MATH_RE = re.compile(r"\$(?:[^$\\\n]|\\[^\n])*\$|\\\((?:[^\\\n]|\\[^)\n])*\\\)")
# What is left of a line with nothing printable: space, braces, backslashes, stars, tildes and column marks.
BARE_RE = re.compile(r"[\s{}\\*~&]*")
# A displayed or inline math environment's \begin or \end (math_spans): what stands between them sits in math.
DISPLAY_ENVS = r"(?:equation|align|alignat|flalign|gather|multline|eqnarray|displaymath|dmath|dgroup|darray)"
MATH_ENVS = r"(?:math|" + DISPLAY_ENVS + r")"
MATH_ENV_RE = re.compile(r"\\(begin|end)\s*\{\s*" + MATH_ENVS + r"\*?\s*\}")
# The environment of a displayed equation or a table (dragged_body), and the \end of one that a line starts with, with
# the punctuation after it.
TABLE_ENVS = r"(?:(?:x|xl|super|long)?tabular[xy]?|longtable|(?:long)?tabu|(?:long|tall)?tblr|NiceTabularX?|array)"
BODY_ENV_RE = re.compile(r"(?:" + DISPLAY_ENVS + r"|IEEEeqnarray(?:box)?|" + TABLE_ENVS + r")\*?")
BODY_END_RE = re.compile(r"\s*\\end\{\s*" + BODY_ENV_RE.pattern + r"\s*\}[\s.,;]*")
# The \end line of an environment TeX reads whole and sets there, so that SyncTeX names it for each word of the
# environment (last_words_above): a beamer frame, a verbatim block, a display or a table.
WHOLE_END_RE = re.compile(r"\s*\\end\{\s*(?:frame|verbatim\*?|" + BODY_ENV_RE.pattern + r")\s*\}\s*")
# What prints the title a manuscript gives above it (whole_blocks): the command, or the environment holding \title.
MAKES_TITLE_RE = re.compile(r"\\(?:maketitle|titlepage)(?![A-Za-z@])")
TITLE_RE = re.compile(r"\\title(?![A-Za-z@])")
# A space of a given height or width, whose length is no text: \vspace{-1mm}.
SPACE_RE = re.compile(r"\\[vh]space\*?\s*\{[^{}]*\}")
# What stands beside an environment's \\begin or \\end and puts no ink on the page (sets_no_ink): a size, shape, family or
# alignment declaration, a label, a space, a length given a value and the options of the captions.
NO_INK_RE = re.compile(
    r"\\(?:tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge|bfseries|mdseries|itshape|slshape"
    r"|scshape|upshape|rmfamily|sffamily|ttfamily|normalfont|selectfont|centering|raggedright|raggedleft|noindent|par"
    r"|smallskip|medskip|bigskip|hfill|vfill|relax)(?![A-Za-z@])"
    r"|" + SPACE_RE.pattern + r"|\\label\s*\{[^{}]*\}|\\captionsetup\*?\s*(?:\[[^][]*\]\s*)?\{[^{}]*\}"
    r"|\\(?:setlength|addtolength)\s*(?:\{\s*\\[A-Za-z@]+\s*\}|\\[A-Za-z@]+)\s*\{[^{}]*\}"
)
# What may hold a $ and opens no math, as TeX reads it (math_spans): a URL or path argument, \url{https://a.org/$x},
# \href[pdfnewwindow]{https://a.org/$x%20y} after its options, or \url|https://a.org/$x| with any other delimiter (a *
# too), which runs to the delimiter's next use or the line's end; a reference or citation key after any options, read
# with an escaped character in it as it is (\label{eq:$x}, \eqref{eq\}$x}, \citep[p.~3]{..}, \cite[50\%]{..}): that of
# \label or a standard reference or citation command (KEY_COMMAND) up to its closing brace, the line's comment or the
# line's end, where it runs on below (\label{eq:$x% going on below: the match's open group, KEY_OPEN), and that of
# another command named like one only where it closes on its line, if need be by its first } even after a \, since a
# macro of the author's named so may print its argument (\myref{$x); and the token \string prints as it is (\string$,
# \string\(), though not a %, which starts a comment.
KEY_COMMAND = r"\\(?:label|(?:eq|page|auto|name|v|c|C)?ref|(?:no)?cite[pt]?)"
LITERAL_ARG_RE = re.compile(
    r"\\(?:url|nolinkurl|path|href(?:\s*\[(?:[^][%\\]|\\.)*\])?)\s*\{[^{}]*\}"
    r"|" + KEY_COMMAND + r"\*?(?:\s*\[(?:[^][%\\]|\\.)*\])*\s*\{(?:[^{}%\\]|\\.)*(?:\}|(?P<open>(?=%)|$))"
    r"|\\(?:[A-Za-z]*ref|cite[A-Za-z]*)\*?(?:\s*\[(?:[^][%\\]|\\.)*\])*\s*\{(?:(?:[^{}%\\]|\\.)*|[^{}%]*)\}"
    r"|\\(?:url|nolinkurl|path)\s*(?P<mark>[^\sA-Za-z{]).*?(?:(?P=mark)|$)|\\string\s*(?:\\(?:[A-Za-z@]+|.)|[^%])"
)
# Put before a closer (math_spans): the line above ends in a reference or citation key left open (LITERAL_ARG_RE), and
# the closer names the math open around the key.
KEY_OPEN = "{"
# What of a line the key left open above holds (math_spans): up to its } (the shut group), or all of the line to its
# comment or end, the key running on; no match where a { or a \ at the line's end comes first.
KEY_REST_RE = re.compile(r"(?:[^{}%\\]|\\.)*(?:(?P<shut>\})|(?=%)|$)")
# Where math may open or close on a line (math_spans): a $, a \[, \], \( or \), a math environment's \begin or
# \end, a \verb, whose text may hold a $, or a reference or citation command, whose key may run on below holding one.
# A line without one leaves math as it is.
MATH_MARK_RE = re.compile(r"\$|\\[][()]|\\verb|" + KEY_COMMAND + "|" + MATH_ENV_RE.pattern)
# What a line in math may hold and print nothing visible (math_spans): an equation's \label{eq:energy}, \nonumber and
# \notag, which only drop its number, style, limit and spacing commands, a line break with its spacing (\\[2pt]),
# \displaybreak and column marks; and an environment's \begin or \end and an \item, which the text's lists and floats
# hold (a matrix's \begin{pmatrix} line prints its parenthesis and is read so too).
SILENT_IN_MATH_RE = re.compile(
    r"\\label\s*\{[^{}]*\}|\\(?:begin|end)\s*\{[^{}]*\}|\\(?:nonumber|notag|displaystyle|textstyle|scriptstyle"
    r"|scriptscriptstyle|limits|nolimits|allowdisplaybreaks|quad|qquad|item)(?![A-Za-z@])\*?|\\[,;:! ]"
    r"|\\\\\*?(?:\s*\[[^][]*\])?|\\displaybreak(?![A-Za-z@])(?:\s*\[[^][]*\])?|&"
)
# How many lines above a range drop_closing_lines reads for math left open at its first line (math_spans): where the
# range's paragraph runs on further, no math is read, so the read stays short on any file.
MATH_REACH = 200
# A closer no delimiter matches: math_spans reads all of a line under it as in math, so a line it finds nothing
# printing on holds nothing in math under any closer.
UNCLOSED = "unclosed"
# A line drawing a picture, in any of \includegraphics's forms (starred, a space before its argument).
PICTURE_RE = re.compile(r"\\includegraphics(?![A-Za-z@])")
# A command that prints its argument as text, so what looks like a key or path in it is printed: \url{https://...},
# \path{results/a.csv}, \texttt{src/main.py}, a run-in label \textbf{Baseline:}, \citetext{arXiv:2401.12345}. Other keys
# (\label{fig:pipeline}, \ref, \cite) print nothing.
PRINTED_ARG_RE = re.compile(
    r"\\(url|nolinkurl|path|text|textbf|textit|textsl|textsc|textrm|textsf|texttt|textmd|textup|textnormal|emph"
    r"|underline|mbox|fbox|citetext)\*?\s*\{([^{}]*)\}"
)
# Where a text command stood on either side of its argument (own_words), until what meets there is known (joined).
JOIN = "\0"
JOINS_RE = re.compile(JOIN + "+")
PICTURE_LINE_RE = re.compile(r"\\includegraphics(\[[^\]]*\])?\{[^{}]*\}")
SECTION_RE = re.compile(r"\s*\\(part|chapter|section|subsection|subsubsection|paragraph)\*?[\[{]")
RUN_IN_HEADING_RE = re.compile(r"\s*\\(?:sub)?paragraph(?![A-Za-z@])")
# A line that starts a list item: \item, with or without a label, after any indentation - not \itemsep or the like.
ITEM_RE = re.compile(r"\s*\\item(?![A-Za-z@])")
# A line that only names a place, which belongs to the heading above it (heading_piece).
LABEL_LINE_RE = re.compile(r"\s*\\label\s*\{[^{}]*\}\s*")
# Environments whose lines TeX prints as they are written: an \item at the head of one of their lines is text, not a list
# item (rung_ladder).
VERBATIM_ENVS = frozenset(
    {"verbatim", "verbatim*", "Verbatim", "Verbatim*", "BVerbatim", "LVerbatim", "lstlisting", "minted", "comment"}
)
# Lists set inline, in the run of a paragraph's text (paralist's, and enumitem's starred ones of its inline option):
# they end no paragraph (ends_paragraph).
INLINE_LISTS = frozenset({"inparaenum", "inparaitem", "inparadesc", "itemize*", "enumerate*", "description*"})
# A heading command with its title, which is no paragraph: a run-in \paragraph{...}'s body after it on the line is one.
HEADING_RE = re.compile(
    r"\\(?:part|chapter|section|subsection|subsubsection|paragraph)\*?(?:" + GAP + BRACKETS + r")?" + GAP + BRACES
)


def printable(line: str) -> str:
    """What of a source line may print words: the line without its comment, environment names, the keys and files of
    reference and file commands (keyless), other key or path arguments and command names (unnamed)."""
    return unnamed(keyless(line))


def keyless(text: str) -> str:
    """A source text without its comments, environment names, and the keys and files of reference and file commands
    (KEY_COMMAND_RE, unkeyed)."""
    return KEY_COMMAND_RE.sub(unkeyed, ENV_TOK_RE.sub(" ", strip_comment(text)))


def unnamed(text: str) -> str:
    """A source text without its key or path arguments (KEY_ARG_RE) and command names, each replaced by a space."""
    return COMMAND_RE.sub(" ", KEY_ARG_RE.sub(" ", text))


def unkeyed(m: re.Match[str]) -> str:
    """A key command (KEY_COMMAND_RE) with each key or file it names replaced by a space; its name, options and notes in
    parentheses stay, as a citation's note prints, groups in it included, but for the keys a reference in them names
    (Section~\\ref{a})."""
    return ARGUMENT_RE.sub(
        lambda a: KEY_COMMAND_RE.sub(unkeyed, a.group(0)) if a.group(0)[0] in "[(" else " ", m.group(0)
    )


def brace_depth(line: str) -> tuple[int, int]:
    """How a source line moves the brace depth, its comment, escaped braces (\\{) and line breaks (\\\\) aside: the
    groups it opens minus those it closes, and how many groups opened on lines above it it closes - the depth's lowest
    point, so a caption closed where a note opens (runs.}\\parbox{4cm}{) closes one though it opens as many."""
    depth = low = 0
    for char in re.sub(r"\\[{}]", "", re.sub(r"\\\\", "", strip_comment(line))):
        if char in "{}":
            depth += 1 if char == "{" else -1
            low = min(low, depth)
    return depth, -low


def source_start(lines: Sequence[str], i: int) -> int:
    """The first line (1-based) of what SyncTeX names line i for: the line where the groups line i closes opened.

    TeX reads a command's argument whole before printing it, so SyncTeX names the line closing the argument for words
    printed from any of its lines: a drag on a two-line caption's first line came back as its second (observed with
    LuaLaTeX). A line closing no group opened above it starts there itself; one closing more than the file opened
    starts at the first line."""
    need = brace_depth(lines[i - 1])[1]
    first, opened = i, 0
    while opened < need and first > 1:
        first -= 1
        opened += brace_depth(lines[first - 1])[0]
    return first


def source_of(lines: Sequence[str], i: int) -> str:
    """Line i (1-based) with the lines above it back to its source_start, joined by newlines."""
    return "\n".join(lines[source_start(lines, i) - 1 : i])


def unwrap(m: re.Match[str]) -> str:
    """A text command (PRINTED_ARG_RE) as the argument it prints: set apart by spaces where the command sets it in
    delimiters of its own (\\citetext, in the citation's parentheses), else marked on either side (JOIN) until what
    meets there is known (joined)."""
    edge = " " if m.group(1) == "citetext" else JOIN
    return edge + m.group(2) + edge


def joined(m: re.Match[str]) -> str:
    """Nothing where text commands stood between letters or digits they print together (a run of JOIN:
    Open\\texttt{FOAM} and \\textsf{Open}\\texttt{FOAM} print OpenFOAM), else a space, so the group around one
    ({\\texttt{a.yaml}}) reads as no key and a command's name before it (\\centering\\texttt{x}, \\emph{see \\S}tests)
    takes in no letter."""
    text, start, end = m.string, m.start(), m.end()
    letters = start > 0 and end < len(text) and text[start - 1].isalnum() and text[end].isalnum()
    return "" if letters and not ends_in_command(text, start) else " "


def ends_in_command(text: str, at: int) -> bool:
    """Whether text[:at] ends in a command's name (\\centering, \\S), which a letter glued to it would lengthen."""
    i = at
    while i > 0 and ("a" <= text[i - 1].lower() <= "z" or text[i - 1] == "@"):
        i -= 1
    return 0 < i < at and text[i - 1] == "\\"


def strip_options(text: str) -> str:
    """A source text without its options (OPTION_RE), each replaced by a space; the command, environment or line break
    they follow stays."""
    return OPTION_RE.sub(lambda m: (m.group(1) or m.group(2) or "") + " ", text)


def brace_ends(line: str, start: int = 0) -> dict[int, int]:
    """Where each group in braces that opens and closes on line from index start on closes: the index of its } by that
    of its {. start is a character the line is read from, not one an escape (\\{, \\}) takes in; an escaped character
    opens and closes none, and a brace whose partner is on another line or before start pairs with none. A pair found
    from start is the pair found from the line's start, as what pairs with a { depends only on what follows it."""
    ends: dict[int, int] = {}
    opened: list[int] = []
    i = start
    while i < len(line):
        if line[i] == "\\":
            i += 2
            continue
        if line[i] == "{":
            opened.append(i)
        elif line[i] == "}" and opened:
            ends[opened.pop()] = i
        i += 1
    return ends


def escaped(line: str, at: int) -> bool:
    """Whether the character at index at of line is escaped: an odd run of backslashes is just before it (\\], not
    \\\\]). The runs before different characters that are not backslashes share no backslash, so reading the run before
    each of them takes time linear in the line's length."""
    run = 0
    while run < at and line[at - run - 1] == "\\":
        run += 1
    return run % 2 == 1


def only_comment(line: str) -> bool:
    """Whether line is a comment and nothing more, which TeX reads past as if the lines around it were one."""
    return "%" in line and not strip_comment(line).strip()


def line_above(lines: Sequence[str], number: int) -> int:
    """The number (1-based) of the nearest line above line number that is more than a comment (only_comment); 0 for
    none."""
    for i in range(number - 2, -1, -1):
        if not only_comment(lines[i]):
            return i + 1
    return 0


def lines_above(lines: Sequence[str], first: int, last: int) -> list[int]:
    """line_above of each line from first to last (1-based, first <= last), the one of line first + k at index k, found
    in one pass down from first's, so a block of comment lines is read once however many lines it is above."""
    above = line_above(lines, first)
    found = [above]
    for i in range(first + 1, last + 1):
        if not only_comment(lines[i - 2]):
            above = i - 1
        found.append(above)
    return found


# A command that sets an image: the words an image prints are in the PDF image, in no manuscript file. Group 1 is the
# \string or \noexpand that writes the command's name instead, None when absent.
IMAGE_RE = re.compile(
    r"(?:(\\(?:string|noexpand))[ \t]*)?"
    r"\\(?:includegraphics|includepdf|includesvg|includeinkscape|includestandalone|epsfig|epsfbox|psfig|pgfimage)"
    r"(?![A-Za-z@])"
)
