"""Pick accuracy bench: a generated two-column paper built through Limn, and 150 drags over two printed words each,
picked tight and loose (docs/handbook/verification.md).

Every word of the paper is a numbered token (w00042...x), so the source line that holds a printed word is known
without SyncTeX. A drag over two neighbouring words on one printed line - from one source line or two adjacent ones -
must get a default range holding both words' lines; a default range that misses them must say so (warn). The raw SyncTeX range is counted against a floor:
on a two-column page a few percent of raw ranges land one source line off (paragraph lines join in print), which the
default range repairs.

Run: uv run pytest -q -m tex src/limn/pins/location/tests/test_pick_bench.py -s
"""

import collections
import random
import re
import subprocess
import xml.etree.ElementTree as ET

import pytest

from limn.administration.serve_documents import RunDocuments, pick_documents
from limn.builds import document_store
from limn.builds.values import BuildOk

from helpers import Base, needs_tex, pick, ps, set_config

SYLLABLES = [
    "vo",
    "mi",
    "dun",
    "ro",
    "pek",
    "zum",
    "fio",
    "ten",
    "ka",
    "mor",
    "gral",
    "tor",
    "quin",
    "lu",
    "bel",
    "sar",
]
TOKEN_RE = re.compile(r"w(\d{5})")
PADS = (0.5, 4.0)  # PDF points around the two words: a tight drag and a loose one
SAMPLE = 150
# % of raw ranges holding both words' lines: 97 measured on this paper, two points less for another TeX Live's line
# breaks (which change the sampled pairs).
RAW_FLOOR = 95


def paper(seed: int = 7) -> str:
    """A two-column article of eight sections: paragraphs of 3-5 source lines of 9 numbered words (some ending in a
    footnote), an itemize, an equation, a short paragraph and a figure with a caption in each."""
    rng = random.Random(seed)
    count = 0

    def words(n):
        """n new numbered words."""
        nonlocal count
        out = []
        for _ in range(n):
            count += 1
            out.append("w%05d%sx" % (count, "".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 3)))))
        return " ".join(out)

    def paragraph(lines):
        """A paragraph of `lines` source lines."""
        out = []
        for _ in range(lines):
            line = words(9)
            if rng.random() < 0.15:
                line += "\\footnote{%s}" % words(6)
            out.append(line)
        return out + [""]

    lines = ["\\documentclass[twocolumn,10pt]{article}", "\\usepackage{amsmath}", "\\begin{document}"]
    for s in range(8):
        lines.append("\\section{Part %s}" % "".join(rng.choice(SYLLABLES) for _ in range(3)))
        for _ in range(rng.randint(4, 6)):
            lines += paragraph(rng.randint(3, 5))
        lines += ["\\begin{itemize}", *("\\item " + words(7) for _ in range(3)), "\\end{itemize}"]
        lines += ["\\begin{equation}", "a_{%d} = b + c \\label{eq:%d}" % (s, s), "\\end{equation}"]
        lines += paragraph(2)
        lines += ["\\begin{figure}[t]", "\\centering", "\\rule{0.8\\linewidth}{2cm}", "\\caption{%s}" % words(8)]
        lines.append("\\end{figure}")
    lines.append("\\end{document}")
    return "\n".join(lines) + "\n"


def pdf_pages(pdf):
    """The PDF's pages with their word boxes, as Poppler reads them (independently of the pick)."""
    xml = subprocess.check_output(["pdftotext", "-bbox", str(pdf), "-"], timeout=30)
    return ET.fromstring(xml).findall(".//{*}page")


@pytest.fixture
def manuscript(request):
    """A fresh application and manuscript tree for the bench."""
    base = Base()
    base.setUp()
    request.addfinalizer(base.tearDown)
    return base


def run_bench(base):
    """Build the paper, drag over sampled word pairs and count where the picks land."""
    base.main.unlink()
    text = paper()
    (base.src / "bench.tex").write_text(text, encoding="utf-8")
    selected = pick_documents(base.src, [], "bench.tex")
    assert isinstance(selected, RunDocuments), selected
    set_config(main=selected.main)
    doc = ps.APP.docs[0]
    built = ps.APP.build_requests.build_all(doc)
    assert isinstance(built, BuildOk), built
    line_of = {m.group(1): n for n, line in enumerate(text.splitlines(), 1) for m in TOKEN_RE.finditer(line)}
    pairs = []
    for number, page in enumerate(pdf_pages(document_store.cur_pages(doc) / doc.pdf_name), 1):
        found = page.findall("{*}word")
        for a, b in zip(found, found[1:], strict=False):
            ka, kb = (TOKEN_RE.match(w.text or "") for w in (a, b))
            if ka and kb and abs(float(a.attrib["yMin"]) - float(b.attrib["yMin"])) < 1:
                lines = sorted((line_of[ka.group(1)], line_of[kb.group(1)]))
                if lines[1] - lines[0] <= 1:  # not two places printed side by side (a column gap, a float)
                    pairs.append((number, a, b, lines[0], lines[1]))
    assert len(pairs) >= SAMPLE, len(pairs)
    tally = collections.Counter()
    for pad in PADS:
        for number, a, b, first, last in random.Random(5).sample(pairs, SAMPLE):
            answer = pick(
                {
                    "page": number,
                    "x0": float(a.attrib["xMin"]) - pad,
                    "y0": float(a.attrib["yMin"]) - pad,
                    "x1": float(b.attrib["xMax"]) + pad,
                    "y1": float(b.attrib["yMax"]) + pad,
                    "pdf_build": built.build,
                }
            )
            if "error" in answer:
                tally["refused"] += 1
                continue
            tally["raw_hit" if answer["raw_lo"] <= first and last <= answer["raw_hi"] else "raw_miss"] += 1
            if answer["lo"] <= first and last <= answer["hi"]:
                tally["default_hit"] += 1
            else:
                tally["default_miss_warned" if answer.get("warn") else "default_miss_silent"] += 1
    print("\npick bench", dict(sorted(tally.items())))
    picks = SAMPLE * len(PADS)
    assert tally["default_hit"] == picks, tally
    assert tally["default_miss_silent"] == 0, tally
    assert 100 * tally["raw_hit"] / picks >= RAW_FLOOR, tally


@pytest.mark.tex
def test_picks_on_a_two_column_paper(manuscript):
    """Every default range holds the dragged words' lines; the raw ranges keep their floor."""
    needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")(run_bench)(manuscript)
