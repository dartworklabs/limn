"""Which pins the work list still names although no pin file holds them.

pins.md is drawn again from pins.jsonl at every write, so a pins.jsonl that was emptied, cut or put back from yesterday
takes the notes of its pins out of pins.md too. Until that moment pins.md is the last file that has them; the store asks
here before it replaces it. Pure.
"""

import re
from collections.abc import Collection

TABLE_HEAD = "| # |"  # how the header of each table of pins begins (limn.pins.listing.render)
ROW_RE = re.compile(r"\| ([0-9]{1,18})[ ·|]")
FENCE_RE = re.compile(
    r"`{3,}"
)  # the fence around a suggested edit's text, longer than any run in it (render.code_fence)
SHOWN = 10  # pin numbers a sentence names


def listed_ids(text: str) -> frozenset[int]:
    """The numbers of the pins in the tables of a pins.md, whatever version drew it: the rows below a header, up to the
    first line that is none. A suggested edit's own text, which stands between two equal fences, is not read: it may be a
    table of the manuscript, with such a header too."""
    found: set[int] = set()
    in_table = False
    fence = ""
    for line in text.split("\n"):
        if fence:
            fence = "" if line == fence else fence
        elif FENCE_RE.fullmatch(line):
            fence, in_table = line, False
        elif line.startswith(TABLE_HEAD):
            in_table = True
        elif not line.startswith("|"):
            in_table = False
        elif in_table and (row := ROW_RE.match(line)):
            found.add(int(row.group(1)))
    return frozenset(found)


def numbers_text(ids: Collection[int]) -> str:
    """Pin numbers as a sentence names them, in order: `#1, #2`, and from the eleventh on only how many more."""
    ordered = sorted(ids)
    more = " and %d more" % (len(ordered) - SHOWN) if len(ordered) > SHOWN else ""
    return ", ".join("#%d" % pid for pid in ordered[:SHOWN]) + more
