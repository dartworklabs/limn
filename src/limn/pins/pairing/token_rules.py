"""What survives translation in a block, how much each thing weighs, and how much two blocks share (spec §3 번역해도
남는 것).

A token is "<kind>:<value>": L a label key, R a reference key, C a citation key, G a graphics or input name, M inline
math with its whitespace removed, X a macro name other than the common ones, N a number, W a Latin word of two or more
characters, lower-cased. A token weighs log(1 + blocks / holders) over the blocks of both documents, and only when both
documents hold it: a word one language alone prints says nothing about which block is which.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence

from limn.pins.pairing.model import Block, Token

LABEL_RE = re.compile(r"\\label\s*\{([^{}]*)\}")
REF_RE = re.compile(r"\\(?:[cC]|eq|auto|page|name|v)?ref\*?\s*\{([^{}]*)\}")
CITE_RE = re.compile(r"\\[A-Za-z]*cite[A-Za-z]*\*?(?:\s*\[[^\]]*\])*\s*\{([^{}]*)\}")
GRAPHIC_RE = re.compile(r"\\(?:includegraphics|input|include)(?:\[[^\]]*\])?\{([^{}]*)\}")
MATH_RE = re.compile(r"(?<!\\)\$([^$]+)(?<!\\)\$|\\\((.+?)\\\)")
MACRO_RE = re.compile(r"\\([A-Za-z@]+)")
NUMBER_RE = re.compile(r"(?<![A-Za-z])\d+(?:[.,]\d+)*")
LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]+")
SPACE_RE = re.compile(r"\s+")
# Macros nearly every block of either language prints, and the ones that make a heading, which every heading it could
# pair with prints too: they tell no block from another.
COMMON_MACROS = frozenset(
    {"textbf", "textit", "emph", "item", "begin", "end", "label", "ref", "cite", "citep", "citet", "par"}
    | {"part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph"}
)
WORD = "W:"


def _code(line: str) -> str:
    """line without its comment: from the first % that no backslash escapes."""
    out: list[str] = []
    k = 0
    while k < len(line):
        if line[k] == "\\" and k + 1 < len(line):
            out.append(line[k : k + 2])
            k += 2
            continue
        if line[k] == "%":
            break
        out.append(line[k])
        k += 1
    return "".join(out)


def labels_of(block: Block) -> Counter[Token]:
    """How many times the block writes each label key (its L tokens), twice in one block counted twice."""
    text = "\n".join(_code(line) for line in block.lines)
    keys = (match[1].strip() for match in LABEL_RE.finditer(text))
    return Counter(Token("L:" + key) for key in keys if key)


def tokens_of(block: Block) -> frozenset[Token]:
    """What a block holds that a translation leaves alone."""
    text = "\n".join(_code(line) for line in block.lines)
    found: set[str] = set()

    def add(kind: str, value: str) -> None:
        value = value.strip()
        if value:
            found.add(kind + ":" + value)

    for match in LABEL_RE.finditer(text):
        add("L", match[1])
    for regex, kind in ((REF_RE, "R"), (CITE_RE, "C"), (GRAPHIC_RE, "G")):
        for match in regex.finditer(text):
            for key in match[1].split(","):
                add(kind, key)
    rest = LABEL_RE.sub(" ", REF_RE.sub(" ", CITE_RE.sub(" ", GRAPHIC_RE.sub(" ", text))))
    for match in MATH_RE.finditer(rest):
        add("M", SPACE_RE.sub("", match[1] or match[2] or ""))
    plain = MATH_RE.sub(" ", rest)
    for match in MACRO_RE.finditer(plain):
        if match[1] not in COMMON_MACROS:
            add("X", match[1])
    plain = MACRO_RE.sub(" ", plain)
    for match in NUMBER_RE.finditer(plain):
        add("N", match[0])
    for match in LATIN_RE.finditer(plain):
        add("W", match[0].lower())
    return frozenset(Token(t) for t in found)


def weights(source: Sequence[frozenset[Token]], translation: Sequence[frozenset[Token]]) -> Mapping[Token, float]:
    """The weight of every token both documents hold: the rarer among the blocks of both, the heavier."""
    in_source = Counter(token for held in source for token in held)
    in_translation = Counter(token for held in translation for token in held)
    total = len(source) + len(translation)
    return {
        token: math.log(1 + total / (count + in_translation[token]))
        for token, count in in_source.items()
        if token in in_translation
    }


def score(a: frozenset[Token], b: frozenset[Token], weight: Mapping[Token, float]) -> float:
    """The share of the weight two blocks hold between them that both hold; 0 when they hold no weight."""
    union = sum(weight.get(token, 0.0) for token in a | b)
    if not union:
        return 0.0
    return sum(weight.get(token, 0.0) for token in a & b) / union


def held(a: frozenset[Token], b: frozenset[Token], weight: Mapping[Token, float]) -> float:
    """The share of a's weight that b also holds, Latin words left out: in an English text they are its ordinary
    words, and the few a Korean text also prints would outweigh a key or a number. 0 when a holds no such weight."""
    hard = [token for token in a if not token.startswith(WORD)]
    total = sum(weight.get(token, 0.0) for token in hard)
    if not total:
        return 0.0
    return sum(weight.get(token, 0.0) for token in hard if token in b) / total
