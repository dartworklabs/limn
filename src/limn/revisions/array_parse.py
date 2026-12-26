"""The environments that set a small array inside a formula: a matrix, cases, an array the document defines.

latexdiff underlines new words and strikes old ones with ulem, which cannot take an alignment apart. So it puts a formula
of a new or deleted sentence in a box when it knows an array in it, and it knows only LaTeX's and amsmath's own. With any
other (psmallmatrix, dcases, \\newenvironment{smat}) one such sentence stopped the whole comparison. array_setting() names
them for latexdiff's ARRENV. Pure: every function only reads bytes.
"""

import re
from collections.abc import Iterable

from limn.revisions.listing_parse import NAMES_MAX, PREAMBLE_MAX

# Regular expressions, for latexdiff: tables, which it does not count among them, and the arrays of mathtools, amsmath
# and nicematrix it lacks. Not split: it does not work in a box.
KNOWN = (
    "tabularx",
    "tabular",
    "tabular[*]",
    "d?r?cases[*]?",
    "[pbvBV]?matrix[*]",
    "[pbvBV]smallmatrix[*]?",
    "smallmatrix[*]",
    "alignedat",
    "[pbvBV]?NiceMatrix",
    "[pbvBV]?NiceArray",
    "ytableau",
)
_DEFINED = re.compile(rb"\\(?:re)?newenvironment\*?[ \t]*\{[ \t]*([A-Za-z][A-Za-z0-9-]{0,60})[ \t]*\}")
_PART = 400  # bytes after the name in which its array is looked for, up to an empty line or the next definition
_PART_END = re.compile(rb"\n[ \t]*\r?\n|\\(?:re)?new(?:environment|command)")
_OPENS_ARRAY = re.compile(
    rb"\\(?:begin[ \t]*\{(?:array|aligned(?:at)?|gathered|d?r?cases\*?|[pbvBV]?(?:small)?matrix\*?)\}"
    rb"|(?:array|matrix|smallmatrix|aligned)(?![A-Za-z@]))"
)
# What makes it more than a part of a formula: a formula or a display of its own.
_OWN_FORMULA = re.compile(
    rb"\$|\\[\[(]|\\begin[ \t]*\{(?:equation|align|gather|displaymath|math|center|table|figure)\*?\}"
)


def own_arrays(sources: Iterable[bytes]) -> tuple[str, ...]:
    """The environments some source defines around an array, for use inside a formula. Sorted, each once, at most
    NAMES_MAX. A definition is read in the first PREAMBLE_MAX bytes of a source."""
    names: set[str] = set()
    for data in sources:
        head = data[:PREAMBLE_MAX]
        for m in _DEFINED.finditer(head):
            end = _PART_END.search(head, m.end(), m.end() + _PART)
            part = head[m.end() : end.start() if end else m.end() + _PART]
            if _OPENS_ARRAY.search(part) and not _OWN_FORMULA.search(part):
                names.add(m[1].decode("ascii"))
    return tuple(sorted(names)[:NAMES_MAX])


def array_setting(sources: Iterable[bytes]) -> str:
    """The part of latexdiff's --add-to-config that names the arrays it does not know, regular expressions."""
    return "ARRENV=" + ";".join((*KNOWN, *own_arrays(sources)))
