"""Pins on HWP and Word documents, through the server: a line is a paragraph, and nothing else changes.

A pin made on paragraph numbers follows its paragraph when others are added or taken out in front of it, keeps its place
while the file cannot be read, takes a suggested edit, and is listed in pins.md with the words that say what its numbers
are. The files are the small ones of helpers_office, written whole again as a word processor or `limn para` does.

Run: uv run pytest -q src/limn/pins/tests/test_paragraph_documents.py
"""

import contextlib
import json
import os
import subprocess
import unittest
import urllib.parse

from limn.builds import built_source
from limn.pins.location.copies_store import SyncedCopies
from limn.platform.paragraphs import paragraph_lines
from limn.runtime.documents import PARAGRAPH_KINDS, Doc

from helpers import Base, jreq, ps, req, split_resp
from helpers_office import Para, Table, docx, hwp, hwpx

TEXTS = ("제목", "% 백분율로 시작하는 문단", "고칠 문단", "끝")
MAKERS = {"보고서.hwp": lambda *p: hwp(p), "보고서.hwpx": lambda *p: hwpx(p), "보고서.docx": docx}


class ParagraphPins(Base):
    """One HWP or Word document `rp`, made anew for each format."""

    def serve(self, name, *paragraphs):
        """Serve the document `name` with these paragraphs."""
        self.file = self.src / name
        self.write(*paragraphs)
        kind = PARAGRAPH_KINDS[self.file.suffix]
        ps.APP.set_docs([Doc("rp", "보고서", kind, self.src, self.file, paths=ps.APP.C.paths)])
        self.addCleanup(ps.APP.set_docs, None)

    def write(self, *paragraphs):
        """Write the document anew, at a time of its own, as saving it does."""
        self.write_bytes(MAKERS[self.file.name](*paragraphs))

    def write_bytes(self, raw):
        """Write these bytes as the document, one second after the last time."""
        self.file.write_bytes(raw)
        self.saves = getattr(self, "saves", 0) + 1
        os.utime(self.file, (1_790_000_000 + self.saves, 1_790_000_000 + self.saves))

    def post(self, path, **body):
        """The status and body of a POST as the local agent."""
        code, _, out = split_resp(self.talk(jreq("POST", path, body)))
        return code, json.loads(out)

    def make(self, lo, hi, **body):
        """The id of a new pin on paragraphs lo to hi."""
        code, made = self.post("/api/pin", doc="rp", file=str(self.file), lo=lo, hi=hi, page=1, note="고쳐 줘", **body)
        self.assertEqual(code, 200, made)
        return made["id"]

    def placed(self, pin):
        """The pin's paragraphs now and whether its text is gone, after the upkeep that matches pins with the files."""
        ps.APP.assembly.pins.startup.maintain()
        found = self.pin(pin)
        return found["lo"], found["hi"], bool(found.get("stale"))

    def test_a_pin_follows_its_paragraph(self):
        """Paragraphs added in front, a table among them, move it on, and taking them out moves it back."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, *TEXTS)
                pin = self.make(3, 3)
                self.write("새 문단", Para(("표",), (Table([[["칸 하나"], ["칸 둘"]]]),)), *TEXTS)
                self.assertEqual(self.placed(pin), (7, 7, False))
                self.write(*TEXTS)
                self.assertEqual(self.placed(pin), (3, 3, False))

    def test_a_pin_saved_after_an_edit_goes_to_the_paragraph_that_was_picked(self):
        """The document is saved between the pick and the pin: the pin is on the picked paragraph where it is now, and
        when that paragraph is gone nothing is saved."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, *TEXTS)
                body = {"doc": "rp", "file": str(self.file), "lo": 3, "hi": 3, "page": 1, "note": "고쳐 줘"}
                body["src_mtime"] = self.shown(3)
                self.write("앞", "그다음", *TEXTS)
                code, made = self.post("/api/pin", **body)
                self.assertEqual((code, made.get("moved")), (200, {"lo": 5, "hi": 5}), made)
                self.assertEqual(self.pin(made["id"])["anchor"]["head"], TEXTS[2])
                body |= {"lo": 5, "hi": 5, "src_mtime": self.shown(5)}
                self.write(*(text for text in TEXTS if text != TEXTS[2]))
                code, refused = self.post("/api/pin", **body)
                self.assertEqual((code, refused.get("reason")), (409, "source_changed"), refused)

    def shown(self, paragraph):
        """The version of the document in which GET /api/snippet shows this paragraph."""
        path = "/api/snippet?doc=rp&file=%s&lo=%d&hi=%d" % (urllib.parse.quote(str(self.file)), paragraph, paragraph)
        code, _, out = split_resp(self.talk(req("GET", path)))
        self.assertEqual(code, 200, out)
        return json.loads(out)["src_mtime"]

    def test_a_paragraph_that_begins_with_a_percent_sign_is_no_comment(self):
        """LaTeX's comment rule does not reach these documents: such a paragraph anchors its pin like any other."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, *TEXTS)
                pin = self.make(2, 3)
                self.assertEqual(self.pin(pin)["anchor"]["head"], TEXTS[1])
                self.write("앞", *TEXTS)
                self.assertEqual(self.placed(pin), (3, 4, False))

    def test_a_file_that_cannot_be_read_for_a_while_moves_no_pin(self):
        """A half-written file is not an empty one: the pin stays, and follows again once the file is whole."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, *TEXTS)
                pin = self.make(3, 3)
                whole = self.file.read_bytes()
                self.write_bytes(whole[: len(whole) // 3])
                with contextlib.suppress(OSError):
                    ps.APP.assembly.pins.startup.maintain()
                self.assertEqual((self.pin(pin)["lo"], self.pin(pin)["hi"]), (3, 3))
                self.write("앞", *TEXTS)
                self.assertEqual(self.placed(pin), (4, 4, False))

    def test_a_suggested_edit_is_made_against_the_paragraph_and_is_listed(self):
        """suggest.base must be the paragraph's text; one line of the new text is one paragraph."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, *TEXTS)
                code, refused = self.post(
                    "/api/pin", doc="rp", file=str(self.file), lo=3, hi=3, page=1, note="n",
                    suggest={"base": "다른 글", "text": "x"},
                )  # fmt: skip
                self.assertNotEqual(code, 200, refused)
                self.make(3, 3, suggest={"base": "고칠 문단", "text": "고친 문단"})
                self.assertIn("고친 문단", ps.APP.C.pins_md.read_text(encoding="utf-8"))

    def test_pins_md_says_that_the_numbers_are_paragraphs_and_how_the_file_is_edited(self):
        """The section title and the guidance line, which an agent of another repository reads first."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, *TEXTS)
                self.make(3, 3)
                text = ps.APP.C.pins_md.read_text(encoding="utf-8")
                self.assertIn("## 보고서 · `rp` · `%s` — 번호는 문단 번호" % name, text.splitlines())
                self.assertIn("`%s L3-L3`" % name, text)
                self.assertIn("limn para show", text)

    def test_a_latex_manuscript_is_listed_as_before(self):
        """The guidance about paragraphs is only for the documents that have them."""
        code, made = self.post("/api/pin", file=str(self.main), lo=4, hi=5, page=1, note="n")
        self.assertEqual(code, 200, made)
        text = ps.APP.C.pins_md.read_text(encoding="utf-8")
        self.assertNotIn("문단 번호", text)
        self.assertNotIn("limn para", text)

    def test_the_pin_of_a_paragraph_an_agent_writes_anew_stays_on_it(self):
        """`limn para set` with other words throughout is what a pin asks for: the pin stays, through this edit and the
        next, and is still told lost once the paragraph is deleted."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, *TEXTS)
                pin = self.make(3, 3)
                for text in ("전혀 새로 쓴 문장이다", "Written in another language"):
                    self.write(*TEXTS[:2], text, TEXTS[3])
                    self.assertEqual(self.placed(pin), (3, 3, False))
                    self.assertEqual(self.pin(pin)["anchor"]["head"], text)
                self.write(*TEXTS[:2], TEXTS[3])
                self.assertEqual(self.placed(pin)[2], True)

    # ---- the version a pin was matched on, after the server started again

    ROWS = ("표", "12.5", "온도", "12.5", "압력", "12.5", "끝")

    def publish(self, name):
        """The pages of a build `name` of the document as it is now, as a build leaves them: what it read, and when that
        was saved."""
        doc = ps.APP.docs[0]
        pages = doc.dir / name
        pages.mkdir(parents=True, exist_ok=True)
        lines = paragraph_lines(self.file.name, self.file.read_bytes())
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode({self.file.name: lines}), encoding="utf-8")
        (doc.dir / "pages.cur").write_text(name, encoding="utf-8")
        entry = {"build": name, "src_mtime": self.file.stat().st_mtime, "seq": self.saves}
        self.builds = [*getattr(self, "builds", ()), entry]
        history = {"seq": self.saves, "last": None, "builds": self.builds}
        (doc.dir / "builds.json").write_text(json.dumps(history), encoding="utf-8")

    def restart(self):
        """What the run remembers of the files is gone, as after a restart of the server."""
        SyncedCopies.__init__(ps.APP.assembly.pins.commands.RT.pin_copies)

    def test_a_pin_follows_an_edit_made_while_no_server_ran(self):
        """The build of the version the pin is on says what it held: a reworded paragraph is found, and of cells that
        read alike the pinned one, though no paragraph of the pins is known by itself."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.builds = []
                self.serve(name, *self.ROWS)
                self.publish("pages-20260101000001-1")
                pin = self.make(4, 4)
                self.restart()
                self.write("새 문단", *self.ROWS)
                self.assertEqual(self.placed(pin), (5, 5, False))

    def test_a_build_made_after_the_edit_does_not_hide_the_one_before(self):
        """The server builds the edited document as it starts: the pages before those on screen still tell."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.builds = []
                self.serve(name, *self.ROWS)
                self.publish("pages-20260101000001-1")
                pin = self.make(4, 4)
                self.restart()
                self.write("새 문단", *self.ROWS)
                self.publish("pages-20260101000002-1")
                self.assertEqual(self.placed(pin), (5, 5, False))

    def test_a_build_of_another_version_moves_no_pin(self):
        """No kept build read the version the pin is on: the pages hold other text at its paragraph, and it is lost."""
        for name in MAKERS:
            with self.subTest(name=name):
                self.builds = []
                self.serve(name, "앞", *self.ROWS)
                self.publish("pages-20260101000001-1")
                self.write(*self.ROWS)
                pin = self.make(4, 4)
                self.restart()
                self.write("새 문단", *self.ROWS)
                self.assertEqual(self.placed(pin)[2], True)

    def test_a_pin_on_a_committed_document_follows_an_edit_made_while_no_server_ran(self):
        """Without a build git has the version, as it has a text file's."""
        long = "압축기의 등엔트로피 효율은 부분 부하에서 떨어진다."
        for name in MAKERS:
            with self.subTest(name=name):
                self.serve(name, "제목", long, "끝")
                who = ["-c", "user.name=Alice", "-c", "user.email=alice@example.com"]
                for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
                    subprocess.run(["git", "-C", str(self.src), *who, *args], check=True, capture_output=True)
                pin = self.make(2, 2)
                self.restart()
                self.write("새 문단", "제목", long.replace("떨어진다", "낮아진다"), "끝")
                self.assertEqual(self.placed(pin), (3, 3, False))


if __name__ == "__main__":
    unittest.main()
