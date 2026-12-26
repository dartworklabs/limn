"""Pins whose text went to another file of the document (docs/adr/0154-a-text-that-goes-to-another-file.md,
docs/handbook/domain.md §다른 파일로 간 글).

Ten chapters are put into one file, a chapter is cut in two, a paragraph goes to another section. A pin goes along when
its text stood once in the document a kept build read and stands once in the document as it is, and stays lost in every
other case: a pin at a wrong place sends an agent to change the wrong text.

Run: uv run pytest -q src/limn/pins/tests/test_moved_texts.py
"""

from __future__ import annotations

import contextlib
import os
import unittest
from collections.abc import Iterator
from pathlib import PurePosixPath
from unittest import mock

from limn.builds import build_history_store, built_source
from limn.pins.location import moved_service
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.missing_service import MissingFiles
from limn.pins.location.moved_rules import DocumentText, MovedText, moved_text, named_files, read_part
from limn.platform.text import SourceLine
from limn.runtime.documents import Doc, DocKind
from limn.security.access import LOCAL_ACTOR

from helpers import Base, add_pin, edit_pin, ps, records
from helpers_office import docx

A = ["Pump number %d was opened and cleaned before the winter." % k for k in range(1, 9)]
B = ["Valve number %d stayed shut while the tank was filled." % k for k in range(1, 9)]
MAIN = [r"\documentclass{article}", r"\begin{document}", r"\input{a}", r"\input{b}", r"\end{document}"]
FILE_A, FILE_B = PurePosixPath("a.tex"), PurePosixPath("b.tex")


class Rule(unittest.TestCase):
    """The decision over texts already read (moved_rules)."""

    def ask(self, was: dict[str, list[str]], now: dict[str, list[str]], lo: int, hi: int) -> MovedText | None:
        """Where lines lo..hi of a.tex went between two states of a document."""
        then, today = (
            DocumentText({PurePosixPath(name): text for name, text in files.items()}) for files in (was, now)
        )
        return moved_text(then, today, FILE_A, was["a.tex"], SourceLine(lo), SourceLine(hi))

    def test_a_text_that_stood_once_and_stands_once_elsewhere_moved_there(self):
        """Blank lines and indents that came on the way do not matter, and the lines are numbered with them."""
        now = {"a.tex": A[:3], "b.tex": [*B, "", "  " + A[3], "", A[4], *A[5:]]}
        self.assertEqual(self.ask({"a.tex": A, "b.tex": B}, now, 4, 5), MovedText(FILE_B, 10, 12, (A[3], A[4])))

    def test_a_text_that_stands_twice_on_either_side_tells_nothing(self):
        """Two places now, or two places then: the pin's could be either."""
        moved = {"a.tex": A[:3], "b.tex": [*B, *A[3:]]}
        self.assertIsNone(self.ask({"a.tex": A, "b.tex": B}, {**moved, "c.tex": A[3:]}, 4, 5))
        self.assertIsNone(self.ask({"a.tex": A, "b.tex": B, "c.tex": A}, moved, 4, 5))

    def test_a_row_that_is_everywhere_goes_by_the_lines_around_it(self):
        """A rule of a table is known by the row beside it, and by nothing when no line beside it tells."""
        rows = [r"\hline", "pressure of the dry pump & 3", r"\hline", r"\hline", r"\hline", r"\hline", r"\hline"]
        now = {"a.tex": ["x"], "b.tex": [*B, *rows]}
        self.assertEqual(self.ask({"a.tex": rows, "b.tex": B}, now, 1, 1), MovedText(FILE_B, 9, 9, (r"\hline",)))
        self.assertIsNone(self.ask({"a.tex": rows, "b.tex": B}, now, 7, 7))

    def test_a_text_of_commands_alone_is_not_known(self):
        """An empty figure may be taken away here and made anew there."""
        frame = [r"\begin{figure}[ht]", r"\centering", r"\end{figure}"]
        self.assertIsNone(self.ask({"a.tex": frame, "b.tex": B}, {"a.tex": ["x"], "b.tex": [*B, *frame]}, 1, 3))

    def test_a_text_changed_on_the_way_is_not_followed(self):
        """One word less, and it is not the text the pin was on."""
        now = {"a.tex": A[:3], "b.tex": [*B, A[3].replace("cleaned", "oiled"), *A[4:]]}
        self.assertIsNone(self.ask({"a.tex": A, "b.tex": B}, now, 4, 4))

    def test_a_search_without_end_is_given_up(self):
        """A passage of lines the document repeats by the thousand is not looked for."""
        same = ["The same words are said in every row."] * 3000
        self.assertIsNone(self.ask({"a.tex": same, "b.tex": B}, {"a.tex": ["x"], "b.tex": same}, 1, 1500))


class Named(unittest.TestCase):
    """Which files a source names (moved_rules.named_files, read_part)."""

    def named(self, file: str, lines: list[str]) -> set[str]:
        """The names found in the lines of file, of a document whose main file is paper/main."""
        main = PurePosixPath("paper/main" + PurePosixPath(file).suffix)
        return {name.as_posix() for name in named_files(PurePosixPath(file), lines, main).may}

    def test_a_latex_name_counts_from_the_main_file_or_from_its_own(self):
        """The suffix may be left out; a comment names nothing, and neither does a label."""
        found = self.named("paper/ch/one.tex", [r"\input{two} \label{three}", r"50\% \include{../four}% \input{five}"])
        self.assertLessEqual({"paper/two.tex", "paper/ch/two.tex", "four.tex", "paper/four.tex"}, found)
        self.assertFalse({name for name in found if "three" in name or "five" in name})

    def test_a_folder_named_with_a_file_is_looked_in(self):
        """The import package takes the folder and the file apart."""
        self.assertIn("paper/ch/end.tex", self.named("paper/main.tex", [r"\import{ch/}{end}"]))

    def test_a_typst_name_counts_from_its_own_file_or_from_the_folder(self):
        """A package is no file."""
        lines = ['#include "two.typ"', '#import "/lib/x.typ": a', '#import "@preview/y:1.0.0"', '// #include "no.typ"']
        self.assertEqual(self.named("paper/ch/one.typ", lines), {"paper/ch/two.typ", "lib/x.typ"})

    def test_what_stands_after_the_end_of_a_document_is_not_read(self):
        """Typst has no such end."""
        lines = ["a", r"\end{document}", "b"]
        self.assertEqual(read_part(PurePosixPath("m.tex"), lines), ["a"])
        self.assertEqual(read_part(PurePosixPath("m.typ"), lines), lines)

    def test_what_typst_passes_over_names_nothing(self):
        """A line comment, a block comment, and one that nothing closes."""
        lines = [
            '#include "a.typ"',
            '// #include "b.typ"',
            '/* #include "c.typ"',
            '*/ #include "d.typ" /*',
            '#include "e.typ"',
        ]
        self.assertEqual(self.named("main.typ", lines), {"a.typ", "d.typ"})

    def test_a_sign_of_a_comment_that_typst_does_not_read_as_one_hides_no_name(self):
        """What a line comment, a string, an address, raw text or an escaped sign holds opens no block comment, and
        what stands behind them is read. A block comment in a block comment ends for itself."""
        hidden = '#include "no.typ"'
        cases = {
            "in a line comment": ["// see /* below"],
            "in a string": ['#let glob = "ch/*"'],
            "in an address": ["https://example.com/*"],
            "in raw text": ["`ls ch/*` and", "```sh", "ls ch/* // all", hidden, "```"],
            "escaped": [r"a \/* b"],
            "behind a name": [f'#import "x.typ" // {hidden}'],
            "in a comment": [f"/* a /* b */ {hidden} */"],
        }
        for where, lines in cases.items():
            with self.subTest(where):
                self.assertEqual(self.named("main.typ", [*lines, '#include "a.typ"']) - {"x.typ"}, {"a.typ"})

    def test_what_an_environment_that_is_not_read_holds_is_not_read_on_its_edges_either(self):
        """The file named on the line that opens or closes a comment or a listing, or on one line with both, may be one
        of the document, and the document does not say so."""
        cases = (
            [r"\begin{comment}\input{no}\end{comment}\input{a}"],
            [r"\begin{comment}\input{no}", r"\input{no}\end{comment}\input{a}"],
            [r"\begin{verbatim}\input{no}\end{verbatim} \begin{lstlisting}\input{no}", r"\end{lstlisting}\input{a}"],
        )
        for lines in cases:
            with self.subTest(lines=lines):
                named = named_files(PurePosixPath("m.tex"), lines, PurePosixPath("m.tex"))
                self.assertLessEqual({PurePosixPath("a.tex"), PurePosixPath("no.tex")}, named.may)
                self.assertIn(PurePosixPath("a.tex"), named.does)
                self.assertNotIn(PurePosixPath("no.tex"), named.does)


class Upkeep(Base):
    """A pin on the fourth line of a.tex, in a document of two files that a build read, as the application keeps it."""

    def setUp(self):
        """The two files, their build and the pin, seen by one upkeep pass."""
        super().setUp()
        self.root = ps.APP.C.src
        self.main = ps.APP.docs[0].main.name
        self.clock = 1_700_000_000
        self.files: dict[str, list[str]] = {}
        self.save({self.main: MAIN, "a.tex": A, "b.tex": B})
        self.build()
        add_pin({"file": str(self.root / "a.tex"), "lo": 4, "hi": 4, "note": "n"}, LOCAL_ACTOR)
        self.upkeep()

    def save(self, files: dict[str, list[str]]) -> None:
        """Save these files a minute after the last save."""
        self.clock += 60
        for name, lines in files.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
            os.utime(path, (self.clock, self.clock))
        self.files.update(files)

    def build(self) -> None:
        """The pages on screen are of the manuscript as it is saved now."""
        pages = ps.APP.docs[0].dir / "pages"
        pages.mkdir(parents=True, exist_ok=True)
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode(self.files), encoding="utf-8")

    @contextlib.contextmanager
    def built_again(self) -> Iterator[None]:
        """A build of the manuscript as it is saved now, which keeps the one before it."""
        (ps.APP.docs[0].dir / "pages").rename(ps.APP.docs[0].dir / "pages.old")
        with mock.patch.object(build_history_store, "previous_pages", lambda doc: doc.dir / "pages.old"):
            self.build()
            yield

    def upkeep(self) -> None:
        """One pass, as the maintenance thread makes one when a watched file changes."""
        ps.APP.assembly.pins.startup.maintain()

    def pin(self) -> dict:
        """The pin as it is stored after an upkeep pass."""
        self.upkeep()
        (pin,) = records(ps.APP.snapshot_pins())
        return pin

    def assert_at(self, name: str, line: int) -> None:
        """The pin is on this line of the file name, by a write that agents see, and pins.md says so."""
        pin = self.pin()
        self.assertEqual((pin["file"], pin["lo"], pin["hi"]), (str(self.root / name), line, line), pin)
        self.assertEqual((pin["name"], pin.get("stale")), (name.rpartition("/")[2], None))
        self.assertEqual(pin["file_rel"], name)
        self.assertGreater(pin["rev"], 0)
        self.assertEqual(pin["synced_at"], (self.root / name).stat().st_mtime)
        shown = ps.APP.C.pins_md.read_text(encoding="utf-8")
        self.assertIn(name, shown)
        self.assertNotIn("위치 잃음", shown)

    def assert_lost(self) -> None:
        """The pin is where it was, and says that its text is gone."""
        pin = self.pin()
        at = (pin["file"], pin["lo"], pin.get("stale"), pin["sync"])
        self.assertEqual(at, (str(self.root / "a.tex"), 4, True, "lost"), pin)

    def test_a_paragraph_moved_to_another_file_takes_its_pin_along(self):
        """The file it left is still there. Later edits of the new file are followed like any."""
        self.save({"a.tex": A[:3], "b.tex": [*B, *A[3:]]})
        self.assert_at("b.tex", 9)
        self.save({"b.tex": ["A new opening.", *B, *A[3:]]})
        self.assert_at("b.tex", 10)

    def test_files_put_into_one_take_their_pins_along(self):
        """a.tex is gone, and no file is like it."""
        (self.root / "a.tex").unlink()
        self.save({self.main: [*MAIN[:2], *A, *MAIN[3:]]})
        self.assert_at(self.main, 6)

    def test_a_file_cut_in_two_keeps_its_pins(self):
        """The new file is read from a folder of its own, named by a command of the import package."""
        self.save(
            {self.main: [*MAIN[:3], r"\subimport{parts/}{end}", *MAIN[3:]], "a.tex": A[:3], "parts/end.tex": A[3:]}
        )
        self.assert_at("parts/end.tex", 1)

    def test_a_pin_lost_between_two_saves_is_found_after_the_second(self):
        """The text was cut out in one save and put in by the next."""
        self.save({"a.tex": A[:3]})
        self.assert_lost()
        self.save({"b.tex": [*B, *A[3:]]})
        self.assert_at("b.tex", 9)

    def test_a_pin_whose_file_went_first_is_found_later(self):
        """The file was deleted before its text was put into the other one."""
        (self.root / "a.tex").unlink()
        self.assert_lost()
        self.save({"b.tex": [*B, *A]})
        self.assert_at("b.tex", 12)

    def test_a_lost_pin_is_found_after_a_restart(self):
        """What the run remembered is gone: the build tells what stood at the pin's lines."""
        self.save({"a.tex": A[:3]})
        self.assert_lost()
        SyncedCopies.__init__(ps.APP.assembly.pins.commands.RT.pin_copies)
        self.save({"b.tex": [*B, *A[3:]]})
        self.assert_at("b.tex", 9)

    def test_a_text_in_a_file_the_document_does_not_read_is_no_target(self):
        """A draft beside the paper and a letter that quotes it hold the text; the paper does not."""
        commented = [*MAIN[:4], r"% \input{draft}", *MAIN[4:]]
        self.save({self.main: commented, "a.tex": A[:3], "draft.tex": A, "letter.tex": [*A, r"\input{b}"]})
        self.assert_lost()

    def test_a_text_that_was_reworded_where_it_stood_stays_there(self):
        """The old wording, quoted elsewhere, does not call the pin away from the new one."""
        self.save({"a.tex": [*A[:3], A[3].replace("cleaned", "oiled"), *A[4:]], "b.tex": [*B, A[3]]})
        pin = self.pin()
        self.assertEqual((pin["file"], pin["lo"], pin.get("stale")), (str(self.root / "a.tex"), 4, None), pin)

    def test_a_text_that_was_copied_and_built_before_it_was_deleted_takes_its_pin_along(self):
        """The two steps of a move by hand, with a build of their own between them. The build before tells which was first."""
        self.save({"b.tex": [*B, A[3]]})
        with self.built_again():
            self.assertEqual(self.pin()["name"], "a.tex")
            self.save({"a.tex": [*A[:3], *A[4:]]})
            self.assert_at("b.tex", 9)

    def test_a_file_that_the_document_may_not_read_waits_for_a_build(self):
        """A name in a part TeX passes over, or given to a command nobody knows, is no sign that the file is read: the
        cut text is in a draft. When a build read the file, it is."""
        dead = (
            [r"\iffalse", r"\input{draft}", r"\fi"],
            [r"\begin{comment}", r"\input{draft}", r"\end{comment}"],
            [r"\todo{draft}"],
        )
        for n, lines in enumerate(dead):
            with self.subTest(lines=lines):
                self.save({self.main: [*MAIN[:4], *lines, *MAIN[4:]], "a.tex": A[:3], "draft.tex": [f"Draft {n}.", *A]})
                self.assert_lost()
        with self.built_again():
            self.assert_at("draft.tex", 5)

    def test_a_file_outside_the_folder_is_passed_over(self):
        """A paper reads the macros of its group from the folder above. They are not read here, nor asked for."""
        (self.root.parent / "shared.tex").write_text("A macro.", encoding="utf-8")
        (self.root / "link.tex").symlink_to(self.root.parent / "shared.tex")
        main = [MAIN[0], r"\input{../shared}", r"\input{link}", *MAIN[1:]]
        self.save({self.main: main, "a.tex": A[:3], "b.tex": [*B, *A[3:]]})
        self.assert_at("b.tex", 9)

    def test_a_pin_put_on_another_text_of_the_same_line_stays_with_it(self):
        """The last look knows where the text went that stood there before. The pin has a new text since, and that one is
        deleted before the next look."""
        self.save({"a.tex": A[:3], "b.tex": [*B, *A[3:]]})
        self.assert_at("b.tex", 9)
        self.save({"a.tex": [*A[:3], "The boiler was left as it had been found that day."]})
        pin = records(ps.APP.snapshot_pins())[0]
        place = {"file": str(self.root / "a.tex"), "lo": 4, "hi": 4}
        edit_pin(pin["id"], {"base_rev": pin["rev"], "loc": place}, LOCAL_ACTOR)
        self.save({"a.tex": A[:3]})
        add_pin({"file": str(self.root / "b.tex"), "lo": 1, "hi": 1, "note": "n"}, LOCAL_ACTOR)
        pin = next(row for row in records(ps.APP.snapshot_pins()) if row["id"] == pin["id"])
        self.assertEqual((pin["name"], pin["lo"], pin.get("stale")), ("a.tex", 4, True), pin)

    def test_without_a_build_the_pin_is_lost_as_before(self):
        """Nothing tells whether the text stood once in the document."""
        (ps.APP.docs[0].dir / "pages" / built_source.SOURCE_NAME).unlink()
        self.save({"a.tex": A[:3], "b.tex": [*B, *A[3:]]})
        self.assert_lost()

    def test_a_document_too_large_to_read_loses_the_pin_as_before(self):
        """The upkeep reads a bounded part of the disk, and a part of a document tells nothing."""
        self.save({"a.tex": A[:3], "b.tex": [*B, *A[3:]]})
        with mock.patch.object(moved_service, "DOCUMENT_BYTES", 200):
            self.assert_lost()

    def test_a_look_that_takes_too_long_leaves_the_rest_to_the_next_one(self):
        """A server that starts waits for the look."""
        self.save({"a.tex": A[:3], "b.tex": [*B, *A[3:]]})
        with mock.patch.object(moved_service, "SEARCH_S", 0.0):
            self.assert_lost()
        self.assert_at("b.tex", 9)

    def test_a_file_changed_after_the_search_does_not_get_the_pin(self):
        """The place is looked at once more under the lock: other lines there are not the pin's."""
        self.save({"a.tex": A[:3], "b.tex": [*B, *A[3:]]})
        commands = ps.APP.assembly.pins.commands
        commands.look_for_files()
        self.save({"b.tex": ["A new opening.", *B, *A[3:]]})
        with mock.patch.object(type(commands), "look_for_files"):
            self.assert_lost()
        self.assert_at("b.tex", 10)

    def test_nothing_is_read_while_every_pin_stands(self):
        """The upkeep runs every minute: the document is read only for a pin whose text left its file."""
        with mock.patch.object(moved_service, "document_now", side_effect=AssertionError("the document was read")):
            self.save({"a.tex": ["A new opening.", *A]})
            self.assert_at("a.tex", 5)


class OneFile(Base):
    """A document of one file, served from a file of another name the next time, without git."""

    def setUp(self):
        """The folder, and no document yet."""
        super().setUp()
        self.root = ps.APP.C.src
        self.addCleanup(ps.APP.set_docs, None)

    def serve(self, name: str, kind: DocKind) -> None:
        """Serve this file of the folder as the one document."""
        file = self.root / name
        ps.APP.set_docs([Doc("rp", "Paper", kind, self.root, file, paths=ps.APP.C.paths)])

    def again(self, name: str, kind: DocKind) -> dict:
        """The pin once a new server serves the document from this file."""
        SyncedCopies.__init__(ps.APP.assembly.pins.commands.RT.pin_copies)
        MissingFiles.__init__(
            ps.APP.assembly.pins.commands.missing, lambda: ps.APP.assembly.pins.commands.RT.pin_copies
        )
        self.serve(name, kind)
        ps.APP.docs[0].withheld_pages = ("pages", self.root.parent / "no pages")  # they are of the other file
        ps.APP.assembly.pins.startup.maintain()
        (pin,) = records(ps.APP.snapshot_pins())
        return pin

    def pinned(self, name: str, kind: DocKind, line: int) -> None:
        """Serve the document and leave a pin on this line."""
        self.serve(name, kind)
        add_pin({"file": str(self.root / name), "lo": line, "hi": line, "note": "n", "doc": "rp"}, LOCAL_ACTOR)
        ps.APP.assembly.pins.startup.maintain()

    def assert_at(self, pin: dict, name: str, line: int) -> None:
        """The pin is on this line of the file name."""
        at = (pin["file"], pin["name"], pin["lo"], pin.get("stale"))
        self.assertEqual(at, (str(self.root / name), name, line, None), pin)

    def test_a_new_version_saved_beside_the_old_one_has_its_pins(self):
        """paper.md stays where it is, and is not what the document is any more."""
        (self.root / "paper.md").write_text("\n".join(A), encoding="utf-8")
        self.pinned("paper.md", "markdown", 4)
        (self.root / "paper_v2.md").write_text("\n".join(["A new opening.", *A]), encoding="utf-8")
        self.assert_at(self.again("paper_v2.md", "markdown"), "paper_v2.md", 5)
        self.assert_at(self.again("paper.md", "markdown"), "paper.md", 4)

    def test_a_text_the_new_version_does_not_have_keeps_its_pin_on_the_old_one(self):
        """The sentence was written anew there: nothing says which one it is."""
        (self.root / "paper.md").write_text("\n".join(A), encoding="utf-8")
        self.pinned("paper.md", "markdown", 4)
        (self.root / "paper_v2.md").write_text("\n".join([*A[:3], *B]), encoding="utf-8")
        self.assert_at(self.again("paper_v2.md", "markdown"), "paper.md", 4)

    def test_the_old_version_is_read_and_indexed_once_for_all_its_pins(self):
        """Hundreds of pins stand on it, and it may be a book."""
        (self.root / "paper.md").write_text("\n".join(A), encoding="utf-8")
        self.serve("paper.md", "markdown")
        for line in range(1, 9):
            add_pin(
                {"file": str(self.root / "paper.md"), "lo": line, "hi": line, "note": "n", "doc": "rp"}, LOCAL_ACTOR
            )
        ps.APP.assembly.pins.startup.maintain()
        (self.root / "paper_v2.md").write_text("\n".join(["A new opening.", *A]), encoding="utf-8")
        self.serve("paper_v2.md", "markdown")
        with mock.patch.object(moved_service, "DocumentText", side_effect=DocumentText) as indexed:
            ps.APP.assembly.pins.startup.maintain()
        self.assertEqual({pin["name"] for pin in records(ps.APP.snapshot_pins())}, {"paper_v2.md"})
        self.assertEqual(indexed.call_count, 2)  # the old version and the new one

    def test_a_renamed_word_document_has_its_pins(self):
        """The old file is gone; its last build, which is not shown any more, tells what stood at the pin's paragraph."""
        (self.root / "paper.docx").write_bytes(docx(*A))
        self.pinned("paper.docx", "word", 4)
        pages = ps.APP.docs[0].dir / "pages"
        pages.mkdir(parents=True, exist_ok=True)
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode({"paper.docx": A}), encoding="utf-8")
        (self.root / "paper.docx").unlink()
        (self.root / "paper_v2.docx").write_bytes(docx("A new opening.", *A))
        self.assert_at(self.again("paper_v2.docx", "word"), "paper_v2.docx", 5)


if __name__ == "__main__":
    unittest.main()
