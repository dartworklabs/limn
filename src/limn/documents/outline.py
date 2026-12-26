"""Outline labels: the section numbers and titles LaTeX wrote to a build's .aux, as the viewer's outline shows them.

The viewer's outline comes from the PDF's own bookmarks; LaTeX's numbering and page labels (``2.1``, ``iv``) are not in
there, so the server reads them from the ``\\@writefile{toc}{\\contentsline ...}`` lines of the .aux that the same page
build published (GET /api/outline-labels, docs/handbook/viewer.md). This module is the pure parser of that text:
no files, no clock. Reading the .aux of the build on screen is limn.documents.reads.outline_labels.

The title conversion is deliberately conservative - a display conversion of a few text macros, never a TeX
evaluator. A title it cannot convert keeps a placeholder row with empty number and title, so the viewer can never
shift every later number onto the wrong entry by index.
"""

import re
import unicodedata

TOC_LEVELS = ("part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph")
LABELS_MAX = 2000  # rows kept from one .aux: as many as the viewer lists of a PDF's outline (OUTLINE_MAX_ENTRIES)
ANCHOR_MAX = 200  # characters kept of a hyperref anchor
PAGE_MAX = 40  # characters kept of a raw page label when the title cannot be converted
_WRAPPERS = {
    "textbf",
    "textit",
    "texttt",
    "textrm",
    "textsf",
    "textsc",
    "emph",
    "mbox",
    "ensuremath",
    "mathrm",
    "mathbf",
    "rensuji",  # digits side by side in a Japanese vertical line
}
_WORDS = {  # macros of letters that print a fixed text (TeX takes the spaces after them)
    "TeX": "TeX",
    "LaTeX": "LaTeX",
    "LaTeXe": "LaTeX2ε",
    "nobreakspace": " ",
    "textbackslash": "\\",
    "textbar": "|",
    "textendash": "–",
    "textemdash": "—",
    "dots": "…",
    "ldots": "…",
    "textellipsis": "…",
    "nonumberline": "",
    "xspace": "",
    "<": "",  # the Japanese classes' own: no space before an opening bracket
    "S": "§",
    "ss": "ß",
    "o": "ø",
    "O": "Ø",
    "l": "ł",
    "L": "Ł",
    "ae": "æ",
    "AE": "Æ",
    "oe": "œ",
    "OE": "Œ",
    "aa": "å",
    "AA": "Å",
    "i": "ı",
    "j": "ȷ",
}
_ACCENTS = {  # accent macros and the combining mark each puts on the letter after it
    "`": "\u0300",
    "'": "\u0301",
    "^": "\u0302",
    "~": "\u0303",
    "=": "\u0304",
    "u": "\u0306",
    ".": "\u0307",
    '"': "\u0308",
    "r": "\u030a",
    "H": "\u030b",
    "v": "\u030c",
    "d": "\u0323",
    "c": "\u0327",
    "k": "\u0328",
}
_TOC_WRITE = re.compile(r"\\@writefile\s*\{toc\}")
_MACRO = re.compile(r"\\([A-Za-z@]+|.)")
_LENGTH = r"(?:\d+(?:\.\d*)?|\.\d+)\s*(?:\\z[wh](?![A-Za-z@])|fil{1,3}|[a-z]{2})"
# What a \hskip or \kern goes on for: its length, signed, and how it may stretch.
_SKIP = re.compile(rf"\s*(-?)\s*{_LENGTH}(?:\s*(?:plus|minus)\s*-?{_LENGTH})*\s?")
_SECTION_SIGN = re.compile(r"\$\s*\\S\s*\$")
_LETTER = re.compile(r"\s*(?:\{\s*)?(\\[ij](?![A-Za-z@])|[^\W\d_])\s*")
_BRACE = re.compile(r"\\.|[{}]", re.DOTALL)
# What stands before the number of a table-of-contents line: LaTeX's and KOMA's \numberline {n}title, memoir's own for
# chapters and parts, and the AMS classes' \tocsection {name}{n}{title}.
_NUMBERLINE = re.compile(r"\s*(?:\\protect\s*)?\\(?:chapter|part)?numberline(?![A-Za-z@])")
_AMS_LINE = re.compile(
    r"\s*(?:\\protect\s*)?\\toc(?:part|chapter|section|subsection|subsubsection|paragraph|subparagraph|appendix)(?![A-Za-z@])"
)


def tex_group(text: str, pos: int) -> tuple[str, int] | None:
    """The balanced ``{...}`` group starting at pos (after optional whitespace): (its content, the index just past its
    closing brace), or None when no group starts there or it never closes. A backslash escapes the next character, so
    ``\\{`` and ``\\}`` do not count as braces."""
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text) or text[pos] != "{":
        return None
    start, depth = pos + 1, 1
    pos += 1
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
            continue
        if text[pos] == "{":
            depth += 1
        elif text[pos] == "}":
            depth -= 1
            if depth == 0:
                return text[start:pos], pos + 1
        pos += 1
    return None


def _accented(text: str, pos: int, mark: str) -> tuple[str, int]:
    """The letter at pos (bare, in a group, or a dotless ``\\i``/``\\j``) under the combining mark, composed, and the
    index just past it. Raises ValueError when no single letter stands there."""
    match = _LETTER.match(text, pos)
    if not match:
        raise ValueError("accent without a letter")
    end = match.end()
    if "{" in match[0]:
        if text[end : end + 1] != "}":
            raise ValueError("accent over more than a letter")
        end += 1
    return unicodedata.normalize("NFC", match[1][-1] + mark), end


def _space(text: str, pos: int, macro: str) -> tuple[str, int]:
    """What the \\hspace, \\hskip or \\kern whose name ends at pos leaves in a title, and the index just past its
    length: a space for a length of the first two, as hyperref writes it into a bookmark, and nothing for one that draws
    back or a kern, which moves letters nearer. Raises ValueError when no length stands there."""
    if macro == "hspace":
        while text[pos : pos + 1] in (" ", "*"):
            pos += 1
        group = tex_group(text, pos)
        if not group:
            raise ValueError("space without a length")
        return "" if group[0].lstrip().startswith("-") else " ", group[1]
    match = _SKIP.match(text, pos)
    if not match:
        raise ValueError("space without a length")
    return "" if match[1] or macro == "kern" else " ", match.end()


def tex_plain(text: str, depth: int = 0) -> str:
    """The display text of a TeX title fragment: text macros unwrapped (\\textbf, \\emph, ... and \\texorpdfstring's PDF
    side), names, text symbols and accented letters written out (_WORDS, _ACCENTS), escaped specials kept, spacing macros
    as spaces (_space), ``~`` as a space, ``---``/``--`` as dashes, whitespace
    collapsed. Conservative display conversion, never a TeX evaluator: raises ValueError for anything else (math, an
    unsupported macro, unbalanced braces, nesting past 12 or text over 4000 characters), and the caller omits the
    label."""
    if depth > 12 or len(text) > 4000:
        raise ValueError("complex title")
    out: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "{":
            group = tex_group(text, i)
            if not group:
                raise ValueError("unbalanced title")
            value, i = group
            out.append(tex_plain(value, depth + 1))
        elif c == "\\":
            match = _MACRO.match(text, i)
            if not match:
                raise ValueError("bad macro")
            macro = match[1]
            i = match.end()
            if macro in ("protect", "relax", "ignorespaces"):
                continue
            if macro in ("&", "%", "#", "_", "$", "{", "}"):
                out.append(macro)
            elif macro in (" ", ",", ";", "quad", "qquad", "enspace"):
                out.append(" ")
            elif macro in ("hspace", "hskip", "kern"):
                space, i = _space(text, i, macro)
                out.append(space)
            elif macro in _WORDS:
                out.append(_WORDS[macro])
                while i < len(text) and text[i].isspace():
                    i += 1
            elif macro in _ACCENTS:
                letter, i = _accented(text, i, _ACCENTS[macro])
                out.append(letter)
            elif macro in _WRAPPERS or macro == "texorpdfstring":
                first = tex_group(text, i)
                if not first:
                    raise ValueError("missing macro group")
                value, i = first
                if macro == "texorpdfstring":
                    second = tex_group(text, i)
                    if not second:
                        raise ValueError("missing PDF title")
                    value, i = second
                out.append(tex_plain(value, depth + 1))
            else:
                raise ValueError("unsupported title macro")
        elif match := _SECTION_SIGN.match(text, i):
            out.append("§")
            i = match.end()
        elif c in "$^_}":
            raise ValueError("unsupported math title")
        else:
            out.append(" " if c == "~" else c)
            i += 1
    return " ".join("".join(out).replace("---", "—").replace("--", "–").split())


def _number_and_title(entry: str) -> tuple[str, str] | None:
    """The number (or '') and the title of a table-of-contents entry, both still TeX, by what the class put before them
    (_NUMBERLINE, _AMS_LINE). None when the macro's groups are not there."""
    if match := _NUMBERLINE.match(entry):
        group = tex_group(entry, match.end())
        return None if group is None else (group[0], entry[group[1] :])
    if match := _AMS_LINE.match(entry):
        name = tex_group(entry, match.end())
        number = name and tex_group(entry, name[1])
        title = number and tex_group(entry, number[1])
        return (number[0], title[0]) if number and title else None
    return "", entry


def _toc_lines(source: str) -> list[str]:
    """The content of the group after each ``\\@writefile{toc}`` of an .aux text, in file order. One whose group never
    closes, as in a file cut short, is left out, and so is one inside another's group. The text is read once however
    many there are: what each group closes with is found in the same pass over the braces."""
    writes = [(match.start(), match.end()) for match in _TOC_WRITE.finditer(source)]
    opens: dict[int, int] = {}  # the brace that opens a group to the start of its \\@writefile
    for start, end in writes:
        while end < len(source) and source[end].isspace():
            end += 1
        if source[end : end + 1] == "{":
            opens[end] = start
    closed: list[tuple[int, int, int]] = []
    waiting: list[int] = []  # the braces open here, a wanted one as its index and any other as -1
    for brace in _BRACE.finditer(source):
        if brace[0] == "{":
            waiting.append(brace.start() if brace.start() in opens else -1)
        elif brace[0] == "}" and waiting and (at := waiting.pop()) >= 0:
            closed.append((opens[at], at + 1, brace.start()))
    lines: list[str] = []
    past = 0
    for start, first, last in sorted(closed):
        if start >= past:
            lines.append(source[first:last])
            past = last
    return lines


def toc_labels(source: str) -> list[dict[str, str]]:
    """The outline rows of an .aux text, in file order, at most LABELS_MAX: each ``\\@writefile{toc}{\\contentsline
    {level}{[\\numberline {number}]title}{page}{anchor}}`` of a sectioning level (TOC_LEVELS) becomes
    {number, title, page, level, anchor}; the forms other classes write the number in are read too (_number_and_title), and the ``\\select@language{...}``
    older babel puts before a line is passed over.
    Other levels (figures, custom lists) and malformed lines are skipped; a row
    whose number, title or page tex_plain cannot convert becomes a placeholder with empty number and title and the raw
    page (cut to PAGE_MAX), so later rows keep their positions."""
    labels: list[dict[str, str]] = []
    for line in _toc_lines(source):
        marker = re.match(r"\s*(?:\\select@language\s*\{\w*\}\s*)?\\contentsline\s*", line)
        if not marker:
            continue
        groups: list[str] = []
        pos = marker.end()
        for _ in range(4):
            group = tex_group(line, pos)
            if not group:
                break
            value, pos = group
            groups.append(value)
        if len(groups) < 3 or groups[0] not in TOC_LEVELS:
            continue
        level, entry, page = groups[:3]
        anchor = groups[3] if len(groups) > 3 else ""
        parts = _number_and_title(entry)
        if parts is None:
            continue
        number, title = parts
        try:
            row = {
                "number": tex_plain(number),
                "title": tex_plain(title),
                "page": tex_plain(page),
                "level": level,
                "anchor": anchor[:ANCHOR_MAX],
            }
        except ValueError:
            # Keep a placeholder so consumers cannot shift all subsequent numbers by index.
            row = {"number": "", "title": "", "page": page[:PAGE_MAX], "level": level, "anchor": anchor[:ANCHOR_MAX]}
        labels.append(row)
        if len(labels) >= LABELS_MAX:
            break
    return labels
