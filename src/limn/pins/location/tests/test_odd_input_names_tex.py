"""A drag on the text of an \\input file whose name is not a plain one, on real builds: the answer names that very file, or
says that no answer can name it.

Run: uv run pytest -q src/limn/pins/location/tests/test_odd_input_names_tex.py
"""

import json
import os
import unicodedata

from limn.pins.location import http as location_http, input as location_input, resolve as pick_resolve
from limn.platform.text import is_utf8

from helpers import Base, needs_tex, ps

# Names that TeX reads from an \input: signs of a shell, of Markdown, of SyncTeX's own lines, and one Python ends a line at.
NAMES = ["a b", "a#b", "a:12", "Line:3", "a|b", "a'b", "[1]", "-ab", "a\u2028b", "a\x85b", "ab "] + [
    unicodedata.normalize(form, "2장 결과") for form in ("NFC", "NFD")
]
WORDS = ["Amber", "Birch", "Cedar", "Daisy", "Elder", "Fennel", "Ginger", "Hazel", "Iris", "Juniper", "Kale", "Laurel"]
WORDS += ["Maple", "Nettle"]
PARAGRAPH = "%s begins this paragraph about heat pumps and tariffs, and %s ends it.\n"


class OddInputNames(Base):
    """Picks in the paragraphs of files read from the main one."""

    def built(self, files):
        """Write each file with its text beside the main one, whose last paragraph is its own, build, and answer the
        document."""
        doc = ps.APP.docs[0]
        for name, text in files.items():
            (self.src / name).write_text(text, encoding="utf-8")
        reads = b"".join(b"\\input{%s}\n\n" % os.fsencode(name) for name in files)
        own = (PARAGRAPH % ("Walnut", "willow")).encode()
        doc.main.write_bytes(b"\\documentclass{article}\n\\begin{document}\n%s%s\\end{document}\n" % (reads, own))
        built = ps.APP.build_requests.build_all(doc)
        self.assertEqual(built.errors if hasattr(built, "errors") else [], [])
        return doc

    def pick(self, doc, word):
        """The pick of the box of word, as pdftotext prints it on the first page."""
        ctx, pages = ps.APP.location_service.context(), doc.dir / (doc.dir / "pages.cur").read_text().strip()
        pdf = pages / (doc.main.stem + ".pdf")
        at = next(one for one in ctx.words.read(pdf, 1, None) if one.text == word)
        box = (at.left + 1, at.top + 1, at.right - 1, at.bottom - 1)
        return pick_resolve.pick(doc, location_input.PickRequest(pages, 1, box, (612.0, 792.0), None), ctx)

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdftotext", "synctex")
    def test_a_pick_names_the_file_of_the_words(self):
        """Every paragraph is answered by its own file and line, whatever the file's name holds."""
        names = dict(zip((name + ".tex" for name in NAMES), WORDS, strict=False))
        doc = self.built({name: "%% one\n" + PARAGRAPH % (word, "oak") for name, word in names.items()})
        for name, word in names.items():
            with self.subTest(name=name):
                got = self.pick(doc, word)
                self.assertIsInstance(got, pick_resolve.Picked)
                self.assertEqual((got.file, got.traced.lo), (self.src / name, 2))

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdftotext", "synctex")
    def test_a_file_named_in_another_encoding_is_said_to_be_so(self):
        """The paragraph of a file with a Latin-1 name, which the main file's own is all but the same as, was answered by
        the main file's; no answer can tell the right file, so the answer says that and is one that JSON holds."""
        name = os.fsdecode(b"r\xe9sum\xe9.tex")
        try:
            (self.src / name).touch()
        except OSError:
            self.skipTest("this disk takes no name that is not UTF-8")
        doc = self.built({name: PARAGRAPH % ("Quince", "quail")})
        got = self.pick(doc, "Quince")
        self.assertEqual(got, pick_resolve.SourceNotNamed(self.src / name))
        body = location_http.pick_answer(got)
        self.assertEqual(body["reason"], "source_unreadable")
        self.assertTrue(is_utf8(json.dumps(body, ensure_ascii=False)))
        own = self.pick(doc, "Walnut")
        self.assertEqual((own.file, own.traced.lo), (doc.main, 5))
