"""A run serving two made-up LaTeX documents declared as a translation pair, for tests that go through the app.

serve_pair(test) writes kr/main.tex and en/main.tex under the test's manuscript, serves them as ms (본문) and en
(English) - with any extra documents after them - and declares the pair ms=en; no pairs.json, so the pair is linked.
In KR and EN lines 3, 5 and 7 are three paragraphs: 3 and 7 share their formula and citation with the other side, 5
shares nothing, so it pairs only by its place between them (a group).
"""

import json
from pathlib import Path

from limn.runtime.documents import Doc, PairDecl

from helpers import ps, set_config

HEAD = "\\documentclass{article}\n\\begin{document}\n"
TAIL = "\\end{document}\n"
KR = HEAD + "Gamma $x=1$ \\cite{k1} ref 42.\n\n가나다 라마바 사아자.\n\nEpsilon $w=5$ \\cite{k3}.\n" + TAIL
EN = HEAD + "Gamma words $x=1$ \\cite{k1} 42.\n\nPlain words here.\n\nEpsilon too $w=5$ \\cite{k3}.\n" + TAIL


def write(root: Path, rel: str, text: str) -> Path:
    """Write text to root/rel, making its folder; the path."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def serve_pair(test, kr: str = KR, en: str = EN, extra: tuple[Doc, ...] = ()) -> tuple[Path, Path]:
    """Serve ms (kr/main.tex) and en (en/main.tex), then extra, and declare ms=en, for a Base test (its src); the
    two main files. The document list is put back when the test ends."""
    kr_main, en_main = write(test.src, "kr/main.tex", kr), write(test.src, "en/main.tex", en)
    paths = ps.APP.C.paths
    ps.APP.set_docs(
        [
            Doc("ms", "본문", "tex", kr_main.parent, kr_main, paths=paths),
            Doc("en", "English", "tex", en_main.parent, en_main, paths=paths),
            *extra,
        ]
    )
    test.addCleanup(ps.APP.set_docs, None)
    set_config(pairs=(PairDecl("ms", "en"),))
    return kr_main, en_main


def write_links(links: dict, fmt: str = "limn-pairs/1") -> None:
    """Write the run's pairs.json with links as its links."""
    ps.APP.C.pairs_file.write_text(json.dumps({"format": fmt, "links": links}) + "\n", encoding="utf-8")
