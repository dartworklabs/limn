"""Generated LaTeX manuscripts whose lines keep a hidden identity across edits, for the re-anchoring bench
(src/limn/pins/location/tests/test_resync_bench.py, docs/adr/0064-resync-follows-edits-by-line-diff.md).

Every line carries its text, a line id and a block id. An edited line keeps its line id, so a pin's true place after
any edits is the span of its surviving line ids. The words are made of syllables: nothing here is a real manuscript.
The drivers re-sync every open pin after every save through a given sync function and count where each one lands.
"""

import collections
import functools
import random
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from limn.pins.location.line_anchors import anchor_of

SYLLABLES = [
    "ka", "lo", "ve", "mi", "tor", "san", "dre", "pel", "qui", "bra", "nus", "fe",
    "gal", "rho", "tin", "mor", "dax", "liv", "sor", "pen", "cu", "zan", "wel", "hob",
]  # fmt: skip
SMALL_WORDS = ["the", "of", "and", "a", "is", "we", "in", "to", "for", "with"]
KINDS = ["para", "para", "para", "line", "figure", "figure", "table", "align", "itemize", "equation"]
OPS = [
    "insert_block",
    "delete_block",
    "modify_line",
    "rewrite_head",
    "move_block",
    "replace_block",
    "insert_line",
    "delete_line",
    "duplicate_block",
    "rewrite_block",
]
OP_WEIGHTS = [16, 8, 24, 6, 5, 4, 12, 8, 5, 4]
# The edits that change a block's own lines where they stand, leaving it fewer of its old lines as they were.
IN_PLACE = ("modify_line", "rewrite_head", "delete_line", "rewrite_block")
# The lines of a float or table that name nothing by themselves: a pin on one is a "weak" pin of the real mix.
WEAK_LINES = ("\\centering", "\\toprule", "\\midrule", "\\bottomrule", "\\end{tabular}")
PATH = "main.tex"
CATEGORIES = ["exact", "near", "lost_ok", "lost_false", "wrong", "wrong_ambiguous"]


@dataclass(frozen=True)
class Line:
    """One manuscript line: its text, the id it keeps across edits and the block it belongs to (0: none)."""

    text: str
    lid: int
    bid: int


@functools.lru_cache(maxsize=256)
def _vocabulary(seed: int) -> tuple[Sequence[str], tuple[object, ...]]:
    """2500 made-up words drawn from seed, in order, and the state of the random source after them. Kept, because the
    tests start from the same few hundred seeds, and making the words takes longer than the save that is measured."""
    rng = random.Random(seed)
    found: set[str] = set()
    while len(found) < 2500:
        word = "".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 4)))
        if len(word) >= 4:
            found.add(word)
    return tuple(sorted(found)), rng.getstate()


@dataclass
class Corpus:
    """One chain's generator: its random source, vocabulary and id counters, and which line was copied from which."""

    rng: random.Random
    words: Sequence[str]
    next_id: int = 0
    figures: int = 0
    copy_of: dict[int, int] = field(default_factory=dict)  # a copied line's id -> the id of the line it copies

    @classmethod
    def seeded(cls, seed: int) -> "Corpus":
        """A generator drawing from seed, with 2500 made-up words."""
        words, state = _vocabulary(seed)
        rng = random.Random()
        rng.setstate(state)
        return cls(rng, words)

    def new_id(self) -> int:
        """A fresh line or block id."""
        self.next_id += 1
        return self.next_id

    def word(self) -> str:
        """A small word, one of the 40 common words (too frequent to weigh), or a rarer one."""
        r = self.rng.random()
        if r < 0.45:
            return self.rng.choice(SMALL_WORDS)
        return self.rng.choice(self.words[:40] if r < 0.65 else self.words)

    def sentence(self, n: int) -> str:
        """n words."""
        return " ".join(self.word() for _ in range(n))

    def texts(self, kind: str) -> list[str]:
        """The lines of a new block of kind."""
        rng = self.rng
        if kind == "para":
            return [self.sentence(rng.randint(8, 14)) + "." for _ in range(rng.randint(2, 7))]
        if kind == "line":
            return [self.sentence(rng.randint(8, 16)) + "."]
        if kind == "figure":
            self.figures += 1
            name = rng.choice(self.words)
            place = rng.choices(["[t]", "[htbp]", "[!t]"], [0.7, 0.2, 0.1])[0]
            return [
                "\\begin{figure}" + place,
                "  \\centering",
                "  \\includegraphics[width=\\linewidth]{figs/%s-%d}" % (name, self.figures),
                "  \\caption{%s.}" % self.sentence(rng.randint(6, 14)),
                "  \\label{fig:%s%d}" % (name, self.figures),
                "\\end{figure}",
            ]
        if kind == "table":
            self.figures += 1
            name = rng.choice(self.words)
            rows = [
                "  %s & %.2f & %.2f \\\\" % (rng.choice(self.words), rng.random() * 9, rng.random() * 9)
                for _ in range(rng.randint(2, 5))
            ]
            return [
                "\\begin{table}[t]",
                "  \\centering",
                "  \\caption{%s.}" % self.sentence(rng.randint(5, 10)),
                "  \\label{tab:%s%d}" % (name, self.figures),
                "  \\begin{tabular}{lcc}",
                "  \\toprule",
                "  Case & A & B \\\\",
                "  \\midrule",
                *rows,
                "  \\bottomrule",
                "  \\end{tabular}",
                "\\end{table}",
            ]
        if kind == "align":
            rows = [
                "  %s_{%d} &= %s_{%d} + %d \\\\"
                % (rng.choice("xyzuvw"), i, rng.choice("abcde"), rng.randint(0, 9), rng.randint(1, 99))
                for i in range(rng.randint(2, 6))
            ]
            return ["\\begin{align}", *rows, "\\end{align}"]
        if kind == "itemize":
            items = ["  \\item %s." % self.sentence(rng.randint(5, 12)) for _ in range(rng.randint(2, 5))]
            return ["\\begin{itemize}", *items, "\\end{itemize}"]
        if kind == "equation":
            formula = "  %s = %s^{%d} + %d" % (
                rng.choice("EFGH"),
                rng.choice("mnpq"),
                rng.randint(2, 4),
                rng.randint(1, 999),
            )
            return ["\\begin{equation}", formula, "\\end{equation}"]
        raise ValueError(kind)

    def block(self, kind: str | None = None) -> list[Line]:
        """A new block of kind (a random one when None), its lines new."""
        bid = self.new_id()
        return [Line(text, self.new_id(), bid) for text in self.texts(kind or self.rng.choice(KINDS))]

    def doc(self) -> list[Line]:
        """A manuscript of six sections of five to ten blocks, blank lines between."""
        out = [Line("\\documentclass{article}", self.new_id(), 0), Line("\\begin{document}", self.new_id(), 0)]
        out.append(Line("", self.new_id(), 0))
        for _ in range(6):
            out += [Line("\\section{%s}" % self.sentence(3), self.new_id(), self.new_id()), Line("", self.new_id(), 0)]
            for _ in range(self.rng.randint(5, 10)):
                out += self.block()
                out.append(Line("", self.new_id(), 0))
        out.append(Line("\\end{document}", self.new_id(), 0))
        return out


def blocks(doc: Sequence[Line]) -> dict[int, list[int]]:
    """Each block's id -> the indices of its lines (blocks only: not the blank lines between them)."""
    out: dict[int, list[int]] = {}
    for i, line in enumerate(doc):
        if line.bid > 0:
            out.setdefault(line.bid, []).append(i)
    return out


def boundaries(doc: Sequence[Line]) -> list[int]:
    """The indices a block may be inserted at: just after a blank line between blocks."""
    return [i + 1 for i, line in enumerate(doc) if line.bid == 0 and line.text == "" and 2 < i < len(doc) - 1]


def mutate(corpus: Corpus, text: str) -> str:
    """text with a third of its longer words replaced (markup at the line start kept)."""
    parts = text.split(" ")
    found = [i for i, part in enumerate(parts) if part.isalpha() and len(part) >= 4]
    if not found:
        return text + " " + corpus.rng.choice(corpus.words)
    for i in corpus.rng.sample(found, k=max(1, len(found) // 3)):
        parts[i] = corpus.rng.choice(corpus.words)
    return " ".join(parts)


def _kind_of(head: str) -> str:
    """The block kind a block's first line opens."""
    for kind in ("figure", "table", "align", "itemize", "equation"):
        if head.startswith("\\begin{%s}" % kind):
            return kind
    return "para"


def edit(corpus: Corpus, doc: list[Line]) -> tuple[list[Line], frozenset[int], frozenset[int]]:
    """One random edit of doc: the new document; the line ids of a block the edit made impossible to tell from a
    replacement - a block replaced in place, or a copied block (or its copy) rewritten - a pin on which that lands
    wrong is counted apart (CATEGORIES's wrong_ambiguous); and the line ids of a block whose own lines the edit
    changed where they stand (IN_PLACE), which Chain.edit marks so when the block was copied in the same save."""
    rng = corpus.rng
    op = rng.choices(OPS, OP_WEIGHTS)[0]
    found = blocks(doc)
    bids = [b for b in found if not doc[found[b][0]].text.startswith("\\section")]
    if not bids:
        return doc, frozenset(), frozenset()
    b = rng.choice(bids)
    idx = found[b]
    texts = [doc[i].text for i in idx]
    lids = frozenset(doc[i].lid for i in idx)
    new = list(doc)
    lo, hi = idx[0], idx[-1]
    end = hi + 2 if hi + 1 < len(doc) and doc[hi + 1].text == "" else hi + 1
    if op == "insert_block":
        at = rng.choice(boundaries(doc))
        new[at:at] = [*corpus.block(), Line("", corpus.new_id(), 0)]
    elif op == "delete_block":
        del new[lo:end]
    elif op == "modify_line":
        lines = [
            i for i in idx if any(c.isalpha() for c in doc[i].text) and not doc[i].text.startswith(("\\begin", "\\end"))
        ]
        if lines:
            i = rng.choice(lines)
            new[i] = Line(mutate(corpus, doc[i].text), doc[i].lid, doc[i].bid)
    elif op == "rewrite_head":
        head = doc[lo].text
        if head.startswith("\\begin{figure}"):
            text = "\\begin{figure}" + rng.choice(["[htbp]", "[!htb]", "[b]", "[t]"])
            if text != head:
                new[lo] = Line(text, doc[lo].lid, b)
        elif not head.startswith("\\begin{"):
            new[lo] = Line(corpus.sentence(rng.randint(6, 12)) + ".", doc[lo].lid, b)
    elif op == "move_block":
        chunk = new[lo:end]
        del new[lo:end]
        at = rng.choice(boundaries(new))
        new[at:at] = chunk
    elif op == "replace_block":
        new[lo : hi + 1] = corpus.block(_kind_of(texts[0]))
        return new, lids, frozenset()
    elif op == "insert_line":
        if len(idx) >= 2:
            at = rng.choice(idx[1:])
            text = (
                "  \\item %s." % corpus.sentence(8)
                if "\\item" in doc[at].text
                else corpus.sentence(rng.randint(8, 14)) + "."
            )
            new.insert(at, Line(text, corpus.new_id(), b))
    elif op == "delete_line":
        inner = idx[1:-1] if texts[0].startswith("\\begin{") else idx
        if len(inner) >= 2:
            del new[rng.choice(inner)]
    elif op == "duplicate_block":
        nb = corpus.new_id()
        copy = [Line(doc[i].text, corpus.new_id(), nb) for i in idx]
        for i, line in zip(idx, copy, strict=True):
            corpus.copy_of[line.lid] = doc[i].lid
        k = rng.randrange(len(copy))
        copy[k] = Line(mutate(corpus, copy[k].text), copy[k].lid, nb)
        new[hi + 1 : hi + 1] = [Line("", corpus.new_id(), 0), *copy]
    elif op == "rewrite_block":
        for i in idx:
            if any(c.isalpha() for c in doc[i].text) and not doc[i].text.startswith(("\\begin", "\\end")):
                new[i] = Line(mutate(corpus, doc[i].text), doc[i].lid, doc[i].bid)
        copied = set(corpus.copy_of) | set(corpus.copy_of.values())
        if lids & copied:
            return new, lids | frozenset(corpus.copy_of.get(lid, lid) for lid in lids), frozenset()
    return new, frozenset(), lids if op in IN_PLACE and new != doc else frozenset()


@dataclass(frozen=True)
class TruePin:
    """A pin as made: the ids of its lines and the words a PDF drag over them would print (its quote)."""

    lids: frozenset[int]
    quote: str


def quote_of(texts: Sequence[str]) -> str:
    """What the PDF shows of these lines: the words with markup dropped, collapsed, at most 160 characters."""
    s = " ".join(texts)
    s = re.sub(r"\\(begin|end)\{[^}]*\}(\[[^\]]*\])?", " ", s)
    s = re.sub(r"\\(label|includegraphics)(\[[^\]]*\])?\{[^}]*\}", " ", s)
    s = re.sub(r"\\[A-Za-z]+", " ", s)
    s = re.sub(r"[{}\\&$_^]", " ", s)
    s = " ".join(s.split())
    return s if len(s) <= 160 else s[:159] + "…"


def make_pins(corpus: Corpus, doc: Sequence[Line], n: int, mix: str) -> list[tuple[int, int, TruePin]]:
    """Up to n pins on distinct blocks, each (lo, hi, truth): a whole block (the default rung) or one or two lines in
    it (a raw drag).

    mix "stress": blocks drawn evenly, 70% with a quote, half the whole-figure pins without one (an image-only drag).
    mix "real": the shares measured on a server's 744 pins - head a text line 75%, a \\begin line 16%, a line without
    words 9%; a quote with words on 93% of environment pins and 81% of text pins."""
    rng = corpus.rng
    found = blocks(doc)
    bids = [b for b in found if not doc[found[b][0]].text.startswith("\\section")]
    envs = [b for b in bids if doc[found[b][0]].text.startswith("\\begin")]
    texts_only = [b for b in bids if b not in envs]
    if mix == "real":
        picks: list[tuple[str, int]] = []
        for _ in range(n):
            r = rng.random()
            if r < 0.75 or not envs:
                picks.append(("text", rng.choice(texts_only)))
            else:
                picks.append(("env" if r < 0.91 else "weak", rng.choice(envs)))
    else:
        picks = [("any", b) for b in rng.sample(bids, k=min(n, len(bids)))]
    out: list[tuple[int, int, TruePin]] = []
    used: set[int] = set()
    for want, b in picks:
        if b in used:
            continue
        used.add(b)
        idx = found[b]
        texts = [doc[i].text for i in idx]
        if want == "weak":
            inner = [i for i in idx if doc[i].text.strip() in WEAK_LINES]
            if not inner:
                continue
            lo = hi = rng.choice(inner)
            whole = False
        elif want in ("env", "text") or rng.random() < 0.75 or len(idx) < 3:
            lo, hi, whole = idx[0], idx[-1], True
            if want == "text" and len(idx) >= 3 and rng.random() < 0.25:
                lo = rng.choice(idx)
                hi, whole = min(lo + rng.randint(0, 1), idx[-1]), False
        else:
            inner = idx[1:-1] if texts[0].startswith("\\begin{") else idx
            lo = rng.choice(inner)
            hi, whole = min(lo + rng.randint(0, 1), inner[-1]), False
        drag = [doc[i].text for i in range(lo, hi + 1)]
        if mix == "real":
            share = 0.93 if want in ("env", "weak") else 0.81
            quote = quote_of(drag) if rng.random() < share else ""
            if want in ("env", "weak") and quote and not any(len(w) >= 4 and w.isalpha() for w in quote.split()):
                quote = quote_of(texts)  # a drag over a float prints its caption and labels
        else:
            quote = quote_of(drag) if rng.random() < 0.7 else ""
            if whole and texts[0].startswith("\\begin{figure}") and rng.random() < 0.5:
                quote = ""  # a drag over the image alone prints no words
        out.append((lo + 1, hi + 1, TruePin(frozenset(doc[i].lid for i in range(lo, hi + 1)), quote)))
    return out


def truth(doc: Sequence[Line], pin: TruePin, copy_of: dict[int, int]) -> tuple[int, int] | None:
    """The 1-based span of the pin's surviving lines; when none survives, of a copy made of them (a block copied
    and its original deleted is a block moved); None when neither is left."""
    places = [i + 1 for i, line in enumerate(doc) if line.lid in pin.lids]
    if not places:
        places = [i + 1 for i, line in enumerate(doc) if copy_of.get(line.lid) in pin.lids]
    return (min(places), max(places)) if places else None


# How many lines past its text, at either end, a range may reach and still count as near: a blank line or a line
# inserted at its edge, not another block.
NEAR_SLACK = 2


def classify(record: dict[str, object], place: tuple[int, int] | None, ambiguous: bool) -> str:
    """Where a re-synced pin landed against its true place: exact, near (overlapping it, reaching at most NEAR_SLACK
    lines past it at either end), lost_ok (lost, its text is gone), lost_false (lost, its text is there), or wrong (a
    place that is not its own, or one that takes in more, said to be right) - wrong_ambiguous for a pin whose block
    went through an edit nothing can tell from a replacement."""
    lo, hi, stale = record["lo"], record["hi"], bool(record.get("stale"))
    if place is None:
        return "lost_ok" if stale else "wrong_ambiguous" if ambiguous else "wrong"
    if stale:
        return "lost_false"
    if (lo, hi) == place:
        return "exact"
    if lo <= place[1] and place[0] <= hi and place[0] - lo <= NEAR_SLACK and hi - place[1] <= NEAR_SLACK:
        return "near"
    return "wrong_ambiguous" if ambiguous else "wrong"


# One re-sync of one file's pin records, as sync_all makes it: (records, the file's lines now, its version - the mtime,
# the versions the run kept by mtime) -> each record re-synced, or None for one that does not change.
Sync = Callable[[list[dict[str, object]], list[str], int, Mapping[int, list[str]]], list["dict[str, object] | None"]]


@dataclass
class Chain:
    """One generated manuscript under edit, its pins as stored records, each with its truth and ambiguity."""

    corpus: Corpus
    doc: list[Line]
    version: int
    records: list[dict[str, object]]
    truths: list[TruePin]
    ambiguous: list[bool]
    copies: dict[int, list[str]]

    @classmethod
    def made(cls, seed: int, mix: str, pins: int = 14) -> "Chain":
        """A new manuscript from seed and its pins, synced at version 1, that version kept."""
        corpus = Corpus.seeded(seed)
        doc = corpus.doc()
        lines = [line.text for line in doc]
        records: list[dict[str, object]] = []
        truths: list[TruePin] = []
        for n, (lo, hi, pin) in enumerate(make_pins(corpus, doc, pins, mix), start=1):
            record: dict[str, object] = {"id": n, "file": PATH, "lo": lo, "hi": hi, "anchor": anchor_of(lines, lo, hi)}
            record.update({"synced_at": 1, "rev": 0})
            if pin.quote:
                record.update({"quote": pin.quote, "via": "synctex"})
            records.append(record)
            truths.append(pin)
        return cls(corpus, doc, 1, records, truths, [False] * len(records), {1: lines})

    def edit(self, n: int) -> None:
        """n edits, saved as one version; a pin whose block an edit made ambiguous is marked so. So is a pin whose
        block was copied and then changed in place within the save, while that copy is still there at the save: the
        copy, one line changed, keeps as many of the old lines as the original now does, or more, so no diff can tell
        which is the pin's. A copy made after the change copies the changed block and confuses nothing new."""
        copies: dict[int, int] = {}  # the copies made in this save: a copy's line id to its original's
        changed: list[tuple[frozenset[int], dict[int, int]]] = []  # blocks changed in place, with the copies before
        for _ in range(n):
            known = set(self.corpus.copy_of)
            self.doc, touched, edited = edit(self.corpus, self.doc)
            if edited & set(copies.values()):
                changed.append((edited, dict(copies)))
            copies.update((lid, self.corpus.copy_of[lid]) for lid in self.corpus.copy_of.keys() - known)
            self._mark(touched)
        alive = {line.lid for line in self.doc}
        for block, before in changed:
            if block & {original for copy, original in before.items() if copy in alive}:  # a copy to take for it
                self._mark(block)
        self.version += 1

    def _mark(self, lids: frozenset[int]) -> None:
        """Mark ambiguous every pin whose lines are among lids."""
        for i, pin in enumerate(self.truths):
            if lids & pin.lids:
                self.ambiguous[i] = True

    def sync(self, sync: Sync, keep: bool) -> list[str]:
        """Re-sync every pin against the version now and return each one's category. keep: the run has the versions
        it synced at (a live server) - else none (a restarted one). The version now is kept afterwards. A pin's
        ambiguity lasts while it stays misplaced: once it lands on its text or is lost, a later wrong place is wrong."""
        lines = [line.text for line in self.doc]
        if not keep:
            self.copies = {}
        for i, new in enumerate(sync(self.records, lines, self.version, self.copies)):
            if new is not None:
                self.records[i] = new
        self.copies[self.version] = lines
        self.copies = {v: self.copies[v] for v in sorted(self.copies)[-2:]}  # two versions, as the run keeps
        kinds = [
            classify(record, truth(self.doc, pin, self.corpus.copy_of), ambiguous)
            for record, pin, ambiguous in zip(self.records, self.truths, self.ambiguous, strict=True)
        ]
        self.ambiguous = [a and kind.startswith("wrong") for a, kind in zip(self.ambiguous, kinds, strict=True)]
        return kinds


def run_live(sync: Sync, chains: int, edits: int, batch: int, mix: str, seed0: int) -> collections.Counter[str]:
    """A live server: chains manuscripts, each saved edits // batch times with batch edits a save, every pin
    classified after every save."""
    tally: collections.Counter[str] = collections.Counter()
    for c in range(chains):
        chain = Chain.made(seed0 + c, mix)
        for _ in range(edits // batch):
            chain.edit(batch)
            tally.update(chain.sync(sync, keep=True))
    return tally


def run_restart(sync: Sync, chains: int, k: int, mix: str, seed0: int, warm: int = 10) -> collections.Counter[str]:
    """A restart: chains manuscripts, each saved warm times on a live server, then k edits made while it was down
    and one re-sync without copies; only that re-sync is classified."""
    tally: collections.Counter[str] = collections.Counter()
    for c in range(chains):
        chain = Chain.made(seed0 + c, mix)
        for _ in range(warm):
            chain.edit(1)
            chain.sync(sync, keep=True)
        chain.edit(k)
        tally.update(chain.sync(sync, keep=False))
    return tally


# The edits one save makes to a block of alike rows (run_alike): what happens to a row, and to the row next to it.
ALIKE_OPS = ["change", "change_both", "delete", "delete_change_next", "swap", "swap_change_both", "insert"]


def alike_rows(corpus: Corpus, n: int) -> list[Line]:
    """A block of n rows of one kind - list items, table rows or sentences - that all say the same but for a subject
    of two words and a number each, so that each keeps at least half the words of any other."""
    rng = corpus.rng
    shape = rng.choice(["  \\item The %s %s %s %d.", "  %s %s & %s & %d \\\\", "%s %s %s %d."])
    said = rng.sample(corpus.words, 5)
    bid = corpus.new_id()
    rows = []
    for _ in range(n):
        first, second = rng.sample(corpus.words, 2)
        rows.append(Line(shape % (first, second, " ".join(said), rng.randint(100, 9999)), corpus.new_id(), bid))
    return rows


def _change_row(corpus: Corpus, row: Line) -> Line:
    """The row with its number changed or one of the words it shares with the others replaced; its subject stays."""
    if corpus.rng.random() < 0.5:
        text = re.sub(r"\d+", lambda _: str(corpus.rng.randint(100, 9999)), row.text)
    else:
        words = [m for m in re.finditer(r"[a-z]{4,}", row.text)][-5:]
        at = corpus.rng.choice(words)
        text = row.text[: at.start()] + corpus.rng.choice(corpus.words) + row.text[at.end() :]
    return Line(text, row.lid, row.bid)


def run_alike(sync: Sync, blocks_: int, op: str, seed0: int) -> collections.Counter[str]:
    """A live server and one save: blocks_ manuscripts, each with a block of two to six alike rows (alike_rows) between
    paragraphs, and the edit op (ALIKE_OPS) made to a row and the one next to it; every pin (_one_save) classified."""
    tally: collections.Counter[str] = collections.Counter()
    for c in range(blocks_):
        corpus = Corpus.seeded(seed0 + c)
        rng = corpus.rng
        above = [*corpus.block("para"), Line("", corpus.new_id(), 0)]
        rows = alike_rows(corpus, rng.randint(2, 6))
        below = [Line("", corpus.new_id(), 0), *corpus.block("para")]
        now = list(rows)
        i = rng.randrange(len(rows))
        j = i + 1 if i == 0 or (i + 1 < len(rows) and rng.random() < 0.5) else i - 1
        if "change" in op:
            now[j] = _change_row(corpus, now[j])
        if op in ("change_both", "swap_change_both"):
            now[i] = _change_row(corpus, now[i])
        if op.startswith("swap"):
            now[i], now[j] = now[j], now[i]
        elif op.startswith("delete"):
            del now[i]
        elif op == "insert":
            now.insert(i, alike_rows(corpus, 1)[0])
        tally.update(_one_save(sync, corpus, above, rows, now, below))
    return tally


# What one save does to a paragraph of one line, and what it brings beside it (run_paragraphs): the rest of the paragraph
# in one of its own, a paragraph on something else, or a sentence of the same kind.
PARAGRAPH_OPS = ["part", "part_blank", "part_before", "add", "add_blank", "add_both", "add_alike"]


def run_paragraphs(sync: Sync, documents: int, op: str, seed0: int) -> collections.Counter[str]:
    """A live server and one save: documents manuscripts of five paragraphs of one line each, as Word and Hangul
    documents and many Markdown and LaTeX sources have them. One is reworded (_change_words) and op (PARAGRAPH_OPS)
    happens to it: what it parts with goes into a paragraph of its own, which is the pin's text as well, and what is
    added is not. Every pin (_one_save) classified."""
    tally: collections.Counter[str] = collections.Counter()
    for c in range(documents):
        corpus = Corpus.seeded(seed0 + c)
        rng = corpus.rng
        if op == "add_alike":
            rows = alike_rows(corpus, 5)
        else:
            rows = [Line(corpus.sentence(rng.randint(30, 90)) + ".", corpus.new_id(), 0) for _ in range(5)]
        i = rng.randrange(len(rows))
        own, blank = rows[i], Line("", 0, 0)
        if op.startswith("part"):
            words = own.text.split(" ")
            at = rng.randint(len(words) // 3, 2 * len(words) // 3)
            first, rest = (Line(" ".join(part), own.lid, 0) for part in (words[:at], words[at:]))
            put = [_change_words(corpus, first), *([blank] if op == "part_blank" else []), rest]
            put = put[::-1] if op == "part_before" else put
        elif op == "add_alike":
            put = [_change_row(corpus, own), alike_rows(corpus, 1)[0]]
            rng.shuffle(put)
        else:
            fresh = [Line(corpus.sentence(rng.randint(30, 90)) + ".", corpus.new_id(), 0) for _ in range(2)]
            put = [_change_words(corpus, own), *([blank] if op == "add_blank" else []), fresh[0]]
            put = [fresh[1], *put] if op == "add_both" else put
        above = [*corpus.block("para"), Line("", corpus.new_id(), 0)]
        below = [Line("", corpus.new_id(), 0), *corpus.block("para")]
        tally.update(_one_save(sync, corpus, above, rows, [*rows[:i], *put, *rows[i + 1 :]], below))
    return tally


# What the suggested text of a pin is (run_suggestions): a sentence of its own, a part of the pin's lines - as they stand
# or joined into one -, the end of its one line, two of its lines joined of which one holds a sign that starts a comment
# in LaTeX, or a paragraph that stands elsewhere in the document. And what the first save does: puts it in the place of
# the pin's lines, touches nothing of them, breaks them anew with the suggested text on lines of its own (a blank line
# before the end of the one line, or the two lines joined), or writes other words there.
SUGGESTIONS = [
    ("fresh", "applied"),
    ("fresh", "untouched"),
    ("own", "applied"),
    ("own", "untouched"),
    ("end", "applied"),
    ("end", "untouched"),
    ("end", "broken"),
    ("signed", "untouched"),
    ("signed", "broken"),
    ("elsewhere", "applied"),
    ("elsewhere", "untouched"),
    ("elsewhere", "rewritten"),
]


def run_suggestions(
    sync: Sync, documents: int, text: str, first: str, keep: bool, seed0: int
) -> collections.Counter[str]:
    """Two saves of documents manuscripts of seven paragraphs of one line, each with a pin on one to three of them that
    suggests a text (SUGGESTIONS: text, and first, what the first save does with it); a line comes in above the pin in
    both saves. keep: a live server, else one that has no version it synced at. The pin classified after each save."""
    tally: collections.Counter[str] = collections.Counter()
    for c in range(documents):
        corpus = Corpus.seeded(seed0 + c)
        rng = corpus.rng
        rows = [Line(corpus.sentence(rng.randint(8, 30)) + ".", corpus.new_id(), 0) for _ in range(7)]
        size = 1 if text == "end" else rng.randint(2 if text in ("own", "signed") else 1, 3)
        at = rng.randint(1, len(rows) - size - 1)
        if text == "signed":
            rows[at] = Line(rows[at].text + " 18\\% of it", rows[at].lid, 0)
        pinned = rows[at : at + size]
        broken = pinned
        if text == "fresh":
            put = [Line(corpus.sentence(rng.randint(8, 30)) + ".", pinned[0].lid, 0)]
        elif text == "own":
            start = rng.randint(0, 1)
            part = pinned[start : start + size - 1]
            joined = Line(" ".join(row.text for row in part), part[0].lid, 0)
            put = [joined] if rng.random() < 0.5 else part
        elif text == "end":
            words = pinned[0].text.split(" ")
            cut = rng.randint(1, len(words) - 1)
            start, end = (Line(" ".join(part), pinned[0].lid, 0) for part in (words[:cut], words[cut:]))
            put, broken = [end], [start, Line("", 0, 0), end]
        elif text == "signed":
            put = [Line(" ".join(row.text for row in pinned[:2]), pinned[0].lid, 0)]
            broken = [*put, *pinned[2:]]
        else:
            put = [Line(rng.choice([*rows[:at], *rows[at + size :]]).text, pinned[0].lid, 0)]
        lines = [row.text for row in rows]
        record: dict[str, object] = {"id": 1, "file": PATH, "lo": at + 1, "hi": at + size, "synced_at": 1, "rev": 0}
        record["anchor"] = anchor_of(lines, at + 1, at + size)
        record["suggest"] = {
            "base": "\n".join(row.text for row in pinned),
            "text": "\n".join(row.text for row in put),
        }
        now = {"applied": put, "broken": broken}.get(first, pinned)
        if first == "rewritten":
            now = [Line(corpus.sentence(rng.randint(8, 30)) + ".", corpus.new_id(), 0)]
        true = TruePin(frozenset(row.lid for row in pinned), "")
        chain = Chain(corpus, [*rows[:at], *now, *rows[at + size :]], 1, [record], [true], [False], {1: lines})
        for _ in range(2):
            chain.doc = [Line(corpus.sentence(5), corpus.new_id(), 0), *chain.doc]
            chain.version += 1
            tally.update(chain.sync(sync, keep))
    return tally


# What one save does with the suggested text of a pinned cell (run_cells): puts it in that cell, puts it on a line of its
# own behind a cell nearby while the pinned one stands, or gives it to another cell of the same value.
CELL_OPS = ["applied", "added", "another"]


def run_cells(sync: Sync, documents: int, op: str, seed0: int) -> collections.Counter[str]:
    """A live server and one save: documents tables with a cell on each line, a name and a value in turn, as Word and
    Hangul documents and tables turned into text have them. The values are few, so the pinned one stands in other rows
    as well. op (CELL_OPS) happens to the value the pin suggests, and up to two rows come in anywhere. The pin
    classified."""
    tally: collections.Counter[str] = collections.Counter()
    names, values = ["steel", "brick", "glass", "timber"], ["TBD", "4.1", "4.2", "n/a"]
    for c in range(documents):
        corpus = Corpus(random.Random(seed0 + c), words=())  # a table of cells has no sentence
        rng = corpus.rng
        cells = [
            Line(rng.choice(kind), corpus.new_id(), 0) for _ in range(rng.randint(3, 6)) for kind in (names, values)
        ]
        at = 2 * rng.randrange(len(cells) // 2) + 1
        pinned, text = cells[at], rng.choice([value for value in ["4.3", *values] if value != cells[at].text])
        lines = [cell.text for cell in cells]
        record: dict[str, object] = {"id": 1, "file": PATH, "lo": at + 1, "hi": at + 1, "synced_at": 1, "rev": 0}
        record["anchor"] = anchor_of(lines, at + 1, at + 1)
        record["suggest"] = {"base": pinned.text, "text": text}
        now = list(cells)
        others = [i for i in range(1, len(cells), 2) if i != at and cells[i].text == pinned.text]
        if op == "applied":
            now[at] = Line(text, pinned.lid, 0)
        elif op == "another" and others:
            changed = min(others, key=lambda i: abs(i - at))
            now[changed] = Line(text, cells[changed].lid, 0)
        else:
            now.insert(max(0, at + rng.randint(-1, 3)), Line(text, corpus.new_id(), 0))
        for _ in range(rng.randint(0, 2)):
            row = [Line(rng.choice(kind), corpus.new_id(), 0) for kind in (names, values)]
            place = 2 * rng.randint(0, len(now) // 2)
            now[place:place] = row
        chain = Chain(corpus, now, 2, [record], [TruePin(frozenset([pinned.lid]), "")], [False], {1: lines})
        tally.update(chain.sync(sync, True))
    return tally


def _change_words(corpus: Corpus, line: Line) -> Line:
    """The line with one in ten of its words replaced, one at least."""
    words = line.text.split(" ")
    for at in corpus.rng.sample(range(len(words)), max(1, len(words) // 10)):
        words[at] = corpus.rng.choice(corpus.words)
    return Line(" ".join(words), line.lid, line.bid)


# What tells the rows of a results table apart (run_table), made of as many words: a word each, a number behind a word
# they all start with, or two words that other rows say too, no two rows the same two.
TABLE_NAMES: dict[str, Callable[[list[str]], list[str]]] = {
    "word": lambda words: words,
    "number": lambda words: ["%s %d" % (words[0], n) for n in range(1, len(words) + 1)],
    "pair": lambda words: _pairs(words),
}
# What the columns of such a table hold: each value is drawn anew when the table is run again.
TABLE_VALUES: dict[str, Callable[[random.Random], str]] = {
    "decimals": lambda rng: "%.1f" % rng.uniform(0, 10),
    "best": lambda rng: "%.1f" % rng.uniform(0, 10),  # with the greatest of each column in bold (_drawn)
    "integers": lambda rng: "%d" % rng.randint(1, 99),
    "kinds": lambda rng: rng.choice(["steel", "brick", "glass", "timber"]),
}
# What one save does to such a table besides: nothing, one row leaves it, or two rows change places around a third.
TABLE_OPS = ["again", "again_delete", "swap_apart"]


def _pairs(words: list[str]) -> list[str]:
    """As many names of two words as there are words: each of a few first words with each of a few second ones."""
    side = next(n for n in range(1, len(words) + 1) if n * n >= len(words))
    return ["%s & %s" % (a, b) for a in words[:side] for b in words[side : 2 * side]][: len(words)]


def _drawn(rng: random.Random, values: str, size: int) -> list[str]:
    """The three columns of values of size rows, drawn now."""
    rows = [[TABLE_VALUES[values](rng) for _ in range(3)] for _ in range(size)]
    if values == "best":
        for column in range(3):
            best = max(rows, key=lambda row: float(row[column]))
            best[column] = "\\textbf{%s}" % best[column]
    return [" & ".join(row) for row in rows]


def run_table(
    sync: Sync, tables: int, size: int, names: str, values: str, op: str, seed0: int
) -> collections.Counter[str]:
    """A live server and one save: tables manuscripts, each with a table of size rows that differ in a name
    (TABLE_NAMES) and in three columns of values (TABLE_VALUES). The table is run again - every value of every row drawn
    anew - and in the same save op happens to it (TABLE_OPS); swap_apart draws only the two rows that move and leaves
    the rest. Every pin (_one_save) classified."""
    tally: collections.Counter[str] = collections.Counter()
    for c in range(tables):
        corpus = Corpus.seeded(seed0 + c)
        rng = corpus.rng
        above = [*corpus.block("para"), Line("", corpus.new_id(), 0)]
        below = [Line("", corpus.new_id(), 0), *corpus.block("para")]
        words = rng.sample(corpus.words, size + 5)
        said = " & ".join(words[size:])
        starts = ["  %s & %s" % (name, said) for name in TABLE_NAMES[names](words[:size])]
        old, new = ([f"{a} & {b} \\\\" for a, b in zip(starts, _drawn(rng, values, size), strict=True)] for _ in "01")
        rows = [Line(text, corpus.new_id(), 0) for text in old]
        i = rng.randrange(size - 2)
        moves = range(size) if op != "swap_apart" else (i, i + 2)
        now = [Line(new[n], row.lid, 0) if n in moves else row for n, row in enumerate(rows)]
        if op == "again_delete":
            del now[i]
        elif op == "swap_apart":
            now[i], now[i + 2] = now[i + 2], now[i]
        tally.update(_one_save(sync, corpus, above, rows, now, below))
    return tally


def _one_save(
    sync: Sync, corpus: Corpus, above: list[Line], rows: list[Line], now: list[Line], below: list[Line]
) -> collections.Counter[str]:
    """The tally of one save that turns rows into now between above and below: a pin on every row and one on every two
    rows, synced at the version before it."""
    lines = [line.text for line in (*above, *rows, *below)]
    spans = [(i, i) for i in range(len(rows))] + [(i, i + 1) for i in range(len(rows) - 1)]
    pins, truths = [], []
    for n, (a, b) in enumerate(spans, start=1):
        lo, hi = len(above) + a + 1, len(above) + b + 1
        pins.append({"id": n, "file": PATH, "lo": lo, "hi": hi, "anchor": anchor_of(lines, lo, hi)})
        pins[-1].update({"synced_at": 1, "rev": 0})
        truths.append(TruePin(frozenset(row.lid for row in rows[a : b + 1]), ""))
    chain = Chain(corpus, [*above, *now, *below], 2, pins, truths, [False] * len(pins), {1: lines})
    return chain.sync(sync, keep=True)


def table(tally: collections.Counter[str]) -> str:
    """One line of shares per category, with counts and the total."""
    n = sum(tally.values()) or 1
    return "  ".join("%s %5.1f%% (%d)" % (k, 100 * tally[k] / n, tally[k]) for k in CATEGORIES) + "  n=%d" % n
