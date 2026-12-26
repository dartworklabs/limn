"""What a document prints as it is written: program listings and verbatim text, in environments and inside a line.

latexdiff knows verbatim, lstlisting and comment, \\verb and \\lstinline. In any other such environment (minted, ffcode, a
listing the document defines) or command it marks words as in running text, and TeX prints the commands of the marks on
the page: the comparison shows \\DIFdelbegin \\DIFdel{...} where the program stands, and says nothing of it.
verbatim_environments() names those a document uses, for latexdiff's VERBATIMENV, and hide_inline_listings() covers the
ones inside a line: latexdiff then takes each one whole. A change in it has no mark, which limn.revisions.unmarked_parse
finds in latexdiff's output. Pure: every function only reads bytes.
"""

import re
from collections.abc import Iterable

PREAMBLE_MAX = 1024 * 1024  # characters of the main file read for definitions; a preamble is far shorter

# Environments of well-known packages (fancyvrb, minted, alltt, spverbatim, verbatimbox, tcolorbox, ffcode, asymptote,
# luacode, pythontex, sagetex, Sweave) and of LaTeX itself. latexdiff's own are not here: it marks some by the line.
KNOWN = frozenset(
    b"Verbatim Verbatim* BVerbatim LVerbatim SaveVerbatim VerbatimOut minted alltt spverbatim verbbox tcblisting "
    b"tcboutputlisting tcbwritetemp ffcode asy asydef luacode luacode* luacodestar pycode pyconsole pyblock pyverbatim "
    b"sageblock sagesilent sageverbatim Sinput Soutput Scode filecontents filecontents* filecontentsdef".split()
)
LATEXDIFFS_OWN = frozenset((b"verbatim", b"verbatim*", b"lstlisting", b"comment"))
NAMES_MAX = 100  # names handed to latexdiff, which builds one regular expression of them

_BRACE = re.compile(r"\\.|[{}]", re.DOTALL)
_BEGIN = re.compile(rb"\\begin[ \t]*\{([A-Za-z][A-Za-z0-9-]{0,60}\*?)\}")
# A definition of one with a package's own command; \newminted[name]{language} without the name defines languagecode.
_DEFINED = re.compile(
    rb"\\(?:lstnewenvironment|(?:Define|Custom|Recustom|New|Renew)VerbatimEnvironment|newverbatim|excludecomment"
    rb"|(?:re)?newtcblisting|(?:New|Renew|Provide|Declare)TCBListing)[ \t]*(?:\[[^\]\n]{0,300}\][ \t]*)?"
    rb"\{[ \t]*([A-Za-z][A-Za-z0-9-]{0,60}\*?)[ \t]*\}"
)
_MINTED = re.compile(
    rb"\\newminted[ \t]*(?:\[[ \t]*([A-Za-z][A-Za-z0-9-]{0,60})[ \t]*\][ \t]*)?\{([A-Za-z0-9-]{1,60})\}"
)
# A definition by hand, and what stands in its first part when the environment's text is read as it is written.
_BY_HAND = re.compile(rb"\\(?:re)?newenvironment\*?[ \t]*\{[ \t]*([A-Za-z][A-Za-z0-9-]{0,60}\*?)[ \t]*\}")
_BY_HAND_READS = re.compile(rb"\\(?:VerbatimEnvironment|verbatim|Verbatim|lstlisting|minted|alltt|comment)(?![A-Za-z])")
_BY_HAND_PART = 600  # bytes after the name in which it is looked for, up to an empty line or the next definition
_BY_HAND_END = re.compile(rb"\n[ \t]*\r?\n|\\(?:re)?newenvironment")

_SHORT_VERB = re.compile(
    rb"\\(?:MakeShortVerb\*?|DefineShortVerb|lstMakeShortInline)[ \t]*(?:\[[^\]\n]{0,300}\][ \t]*)?(?:\{[ \t]*)?\\?([!-/:-@^_`|~])"
)
_INLINE = re.compile(
    rb"\\(?:(?:Verb|spverb)\*?(?:\[[^\]\n]{0,300}\])?|mint(?:inline)?(?:\[[^\]\n]{0,300}\])?\{[^{}\n]{0,60}\})"
    rb"(?:([^\s\w{}\[*\\])[^\n]*?\1|\{[^{}\n]*\})"
)
INLINE = b"\\LimnInlineListing"
# A length written plain TeX's way, whose digits latexdiff parts from their unit; and what stands for it. No two of its
# parts can hold the same blanks: tried in every way, a line of them takes the square of its length.
_NUMBER = (
    rb"[ \t]*(?:[-+]+[ \t]*)?(?:(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]*)[ \t]*)?(?:true[ \t]*)?"
    rb"(?:pt|pc|in|bp|cm|mm|dd|cc|sp|em|ex|mu|fill?l?|\\[A-Za-z@]+)"
)
_LENGTH = re.compile(
    rb"\\(?:[vhm]skip|m?kern)(?![A-Za-z@])"
    + _NUMBER
    + rb"(?:[ \t]+plus"
    + _NUMBER
    + rb")?(?:[ \t]+minus"
    + _NUMBER
    + rb")?"
)
LENGTH = b"\\LimnLength"
_HIDDEN = re.compile(rb"(?:" + re.escape(INLINE) + rb"|" + re.escape(LENGTH) + rb")\{((?:[0-9a-f]{2})+)\}")


def brace_pairs(text: str) -> dict[int, int]:
    """The index of each { in text (an escaped \\{ is not one) mapped to the index of its matching }; a { that never
    closes is absent. One pass, so finding every body costs no more than reading the text once."""
    pairs: dict[int, int] = {}
    open_at: list[int] = []
    for m in _BRACE.finditer(text):
        if m.group(0) == "{":
            open_at.append(m.start())
        elif m.group(0) == "}" and open_at:
            pairs[open_at.pop()] = m.start()
    return pairs


def verbatim_environments(sources: Iterable[bytes]) -> tuple[bytes, ...]:
    """The environments sources open with \\begin that print their text as it is written: well-known ones (KNOWN) and those
    some source defines with a listing package's command or, by hand, around such an environment. Sorted, each once, at
    most NAMES_MAX, without the ones latexdiff knows itself. A definition is read in the first PREAMBLE_MAX bytes of a
    source. A name defined for something else too counts: latexdiff then marks nothing inside it, which is said
    (limn.revisions.unmarked_parse), while marks inside a listing are printed."""
    used: set[bytes] = set()
    prints = set(KNOWN)
    for data in sources:
        used.update(m[1] for m in _BEGIN.finditer(data))
        head = data[:PREAMBLE_MAX]
        prints.update(m[1] for m in _DEFINED.finditer(head))
        for minted in _MINTED.finditer(head):
            name = minted[1] or minted[2] + b"code"
            prints.update((name, name + b"*"))
        for m in _BY_HAND.finditer(head):
            end = _BY_HAND_END.search(head, m.end(), m.end() + _BY_HAND_PART)
            if _BY_HAND_READS.search(head, m.end(), end.start() if end else m.end() + _BY_HAND_PART):
                prints.add(m[1])
    return tuple(sorted((used & prints) - LATEXDIFFS_OWN)[:NAMES_MAX])


def verbatim_setting(names: Iterable[bytes]) -> str:
    """The part of latexdiff's --add-to-config that names these environments, regular expressions; "" for none."""
    listed = ";".join(name.decode("ascii").replace("*", "[*]") for name in names)
    return ",VERBATIMENV=" + listed if listed else ""


def short_verb_characters(sources: Iterable[bytes]) -> bytes:
    """The characters some source makes a short form of \\verb (\\MakeShortVerb and its kin), each once, sorted."""
    return bytes(sorted({m[1][0] for data in sources for m in _SHORT_VERB.finditer(data[:PREAMBLE_MAX])}))


def hide_inline_listings(data: bytes, characters: bytes) -> bytes:
    """A TeX source in which each listing inside a line that latexdiff does not know (\\Verb, \\mintinline, a short form
    made of one of characters) is one command without words, INLINE and its bytes in hexadecimal: latexdiff then takes
    it whole. show_hidden turns it back, byte for byte."""
    hide = _INLINE
    if characters:
        short = b"|".join(b"(?<!\\\\)%b[^%b\n]+%b" % ((re.escape(bytes((c,))),) * 3) for c in characters)
        hide = re.compile(_INLINE.pattern + b"|" + short)
    return hide.sub(lambda m: INLINE + b"{" + m[0].hex().encode("ascii") + b"}", data)


def hide_lengths(data: bytes) -> bytes:
    """A TeX source in which each length of plain TeX (\\vskip0.3cm plus 2pt) is one command without words, LENGTH and its
    bytes in hexadecimal, for show_hidden to turn back."""
    return _LENGTH.sub(lambda m: LENGTH + b"{" + m[0].hex().encode("ascii") + b"}", data)


def show_hidden(data: bytes) -> bytes:
    """data with what hide_inline_listings and hide_lengths hid, byte for byte."""
    return _HIDDEN.sub(lambda m: bytes.fromhex(m[1].decode("ascii")), data)
