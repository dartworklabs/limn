"""Which pages of two PDFs show the same (limn.builds.pdf_page_parse): only what is drawn counts, and what is not
surely known has no digest."""

import random
import re
import unittest
import zlib

from limn.builds.pdf_page_parse import page_digests

FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /ABCDEF+F /FontDescriptor << /Type /FontDescriptor /FontFile %s >> >>"


def pdf(objects: dict[int, bytes], root: int = 1, extra: bytes = b"") -> bytes:
    """A PDF of the objects given by number, in the order given, with a plain table of places."""
    out, places = b"%PDF-1.5\n", {}
    for number, body in objects.items():
        places[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    at = len(out)
    out += b"xref\n0 1\n0000000000 65535 f \n"
    for number, place in sorted(places.items()):
        out += b"%d 1\n%010d 00000 n \n" % (number, place)
    return out + b"trailer\n<< /Size %d /Root %d 0 R %s >>\nstartxref\n%d\n%%%%EOF\n" % (
        max(objects) + 1,
        root,
        extra,
        at,
    )


def packed(objects: dict[int, bytes], root: int = 1, blanks: int = 0, again: int = 0, columns: int = 6) -> bytes:
    """The same as pdf, as TeX writes it: what is no stream lies in a stream of objects, and the places in another. For
    a file that costs more than it is worth: so many blanks behind the objects, the first 50,000 places so many times
    again behind the table, and another width of its rows."""
    loose = {number: body for number, body in objects.items() if b"stream" in body}
    inside = [(number, body) for number, body in objects.items() if number not in loose]
    group, places = max(objects) + 1, max(objects) + 2
    head, bodies = b"", b""
    for number, body in inside:
        head += b"%d %d " % (number, len(bodies))
        bodies += body + b" "
    out, rows = b"%PDF-1.5\n", {number: (2, group, index) for index, (number, _) in enumerate(inside)}
    held = stream(
        zlib.compress(head + bodies + b" " * blanks),
        b"/Type /ObjStm /N %d /First %d /Filter /FlateDecode" % (len(inside), len(head)),
    )
    for number, body in [*loose.items(), (group, held)]:
        rows[number] = (1, len(out), 0)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    rows[places], rows[0] = (1, len(out), 0), (0, 0, 0)
    before, data = bytes(6), b""
    for number in sorted(rows):
        kind, where, last = rows[number]
        row = bytes([kind]) + where.to_bytes(4, "big") + bytes([last])
        data += b"\2" + bytes((a - b) % 256 for a, b in zip(row, before, strict=True))
        before = row
    index = b" ".join(b"%d 1" % number for number in sorted(rows)) + b" 0 50000" * again
    data += b"\2" + bytes((0 - b) % 256 for b in before) + bytes(7 * max(0, 50000 * again - 1)) if again else b""
    about = b"/Type /XRef /W [1 4 1] /Index [%s] /Size %d /Root %d 0 R /Filter /FlateDecode" % (index, places + 1, root)
    table = stream(zlib.compress(data), about + b" /DecodeParms << /Columns %d /Predictor 12 >>" % columns)
    return out + b"%d 0 obj\n%s\nendobj\nstartxref\n%d\n%%%%EOF\n" % (places, table, rows[places][1])


def stream(data: bytes, about: bytes = b"") -> bytes:
    """A stream object of data."""
    return b"<< /Length %d %s >>\nstream\n%s\nendstream" % (len(data), about, data)


def paper(
    *texts: bytes, notes: bytes = b"", font: bytes = b"5 0 R", more: dict[int, bytes] | None = None
) -> dict[int, bytes]:
    """The objects of a document with one page for each text, one font for all and its program in object 5. Every page
    has `notes` in its list of links."""
    pages = range(10, 10 + 2 * len(texts), 2)
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /MediaBox [0 0 200 300] /Resources << /Font << /F 4 0 R >> >> /Count %d /Kids [%s] >>"
        % (len(texts), b" ".join(b"%d 0 R" % page for page in pages)),
        4: FONT % font,
        5: stream(b"letters"),
    }
    for page, text in zip(pages, texts, strict=True):
        objects[page] = b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R /Annots [%s] >>" % (page + 1, notes)
        objects[page + 1] = stream(text)
    return {**objects, **(more or {})}


def link(told: bytes) -> bytes:
    """A link that says `told` besides its place."""
    return b"<< /Type /Annot /Subtype /Link /Rect [1 2 3 4] /Border [0 0 1] %s >>" % told


class TheSamePages(unittest.TestCase):
    """What leaves a page's digest alone, and what changes it."""

    def test_an_edited_page_changes_alone(self):
        """In either way of writing a PDF; the pages beside it keep what they show, wherever they stand."""
        for write in (pdf, packed):
            with self.subTest(write.__name__):
                before = page_digests(write(paper(b"one", b"two", b"three")))
                after = page_digests(write(paper(b"one", b"new", b"2", b"three")))
                self.assertNotIn(None, before)
                self.assertEqual(len(set(before)), 3)
                self.assertEqual((after[0], after[3]), (before[0], before[2]))
                self.assertFalse({after[1], after[2]} & set(before))

    def test_numbers_and_places_of_the_objects_do_not_count(self):
        """An object written elsewhere under another number is the same object."""
        plain = paper(b"one", b"two")
        moved = {
            number + 7: re.sub(rb"(\d+) 0 R", lambda m: b"%d 0 R" % (int(m[1]) + 7), body)
            for number, body in reversed(plain.items())
        }
        self.assertEqual(page_digests(pdf(moved, root=8)), page_digests(pdf(plain)))
        self.assertEqual(page_digests(packed(plain)), page_digests(pdf(plain)))

    def test_where_a_link_leads_does_not_count_but_its_frame_does(self):
        """Every edit moves the places links lead to; a frame in another colour is seen."""
        there = page_digests(pdf(paper(b"one", b"two", notes=link(b"/Dest [10 0 R /XYZ 1 2 0] /StructParent 4"))))
        elsewhere = page_digests(pdf(paper(b"one", b"two", notes=link(b"/A << /S /GoTo /D [12 0 R /Fit] >>"))))
        framed = page_digests(pdf(paper(b"one", b"two", notes=link(b"/C [1 0 0]"))))
        self.assertNotIn(None, there)
        self.assertEqual(there, elsewhere)
        self.assertFalse(set(there) & set(framed))

    def test_the_letters_that_mark_a_font_held_in_part_do_not_count(self):
        """XeTeX takes other ones at each run, in the font's name and in its packed program; the rest of the program
        counts."""

        def held(tag: bytes, letters: bytes) -> bytes:
            about = b"<< /Type /FontDescriptor /FontName /%s+F /FontFile3 5 0 R >>" % tag
            font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s+F /FontDescriptor %s >>" % (tag, about)
            program = stream(zlib.compress(tag + b"+F" + letters), b"/Subtype /Type1C /Filter /FlateDecode")
            return pdf(paper(b"one", more={4: font, 5: program}))

        plain = page_digests(held(b"ABCDEF", b"letters"))
        self.assertNotIn(None, plain)
        self.assertEqual(page_digests(held(b"GHIJKL", b"letters")), plain)
        self.assertNotEqual(page_digests(held(b"GHIJKL", b"others")), plain)
        moved = [page_digests(held(b"ABCDEF", letters)) for letters in (b"1ABCDEF+2", b"12ABCDEF+")]
        self.assertNotEqual(*moved)  # where the letters stand counts

    def test_everything_a_page_draws_with_counts(self):
        """The program of a font, the paper and the turn it has from above, and the layers of the document."""
        plain = page_digests(pdf(paper(b"one", b"two")))
        tree = paper(b"one", b"two")
        others = {
            "font": paper(b"one", b"two", more={5: stream(b"other letters")}),
            "paper": {**tree, 2: tree[2].replace(b"200", b"210")},
            "turn": {**tree, 2: tree[2].replace(b"/Count", b"/Rotate 90 /Count")},
            "layers": {**tree, 1: tree[1].replace(b"/Pages", b"/OCProperties << /D << /OFF [] >> >> /Pages")},
        }
        for what, objects in others.items():
            with self.subTest(what):
                got = page_digests(pdf(objects))
                self.assertNotIn(None, got)
                self.assertFalse(set(got) & set(plain))

    def test_which_of_two_layers_of_one_name_a_page_uses_counts(self):
        """They say the same of themselves, and the document shows one and hides the other."""

        def used(layer: bytes, hidden: bytes) -> bytes:
            layers = b"<< /OCGs [20 0 R 21 0 R] /D << /OFF [%s 0 R] >> >>" % hidden
            tree = paper(b"/OC /L BDC EMC", more={number: b"<< /Type /OCG /Name (Same) >>" for number in (20, 21)})
            tree[1] = tree[1].replace(b"/Pages", b"/OCProperties %s /Pages" % layers)
            tree[10] = tree[10].replace(b"/Parent", b"/Resources << /Properties << /L %s 0 R >> >> /Parent" % layer)
            return pdf(tree)

        shown = page_digests(used(b"20", hidden=b"21"))
        self.assertNotIn(None, shown)
        self.assertNotEqual(page_digests(used(b"21", hidden=b"21")), shown)
        self.assertNotEqual(page_digests(used(b"20", hidden=b"20")), shown)

    def test_a_newer_version_of_an_object_counts(self):
        """A PDF changed by adding to its end shows what was added."""
        first = pdf(paper(b"one", b"two"))
        at = len(first)
        added = first + b"13 0 obj\n%s\nendobj\n" % stream(b"new")
        begun = int(re.findall(rb"startxref\n(\d+)", first)[-1])
        table = b"xref\n13 1\n%010d 00000 n \ntrailer\n<< /Size 14 /Root 1 0 R /Prev %d >>\nstartxref\n%d\n%%%%EOF\n"
        self.assertEqual(
            page_digests(added + table % (at, begun, len(added))), page_digests(pdf(paper(b"one", b"new")))
        )


class PagesNotSureOf(unittest.TestCase):
    """What has no digest, so that it is drawn."""

    def test_a_page_with_something_the_file_does_not_settle_has_none(self):
        """A font the machine must find, a note that is no link, a circle, and a page reached from a drawing; the page
        beside it keeps its own."""
        shown = {
            "font": b"<< /Font << /G << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >>",
            "circle": b"<< /XObject 20 0 R >>",
            "page": b"<< /Properties 12 0 R >>",
        }
        for what, resources in shown.items():
            with self.subTest(what):
                objects = paper(b"one", b"two", more={20: b"<< /X 21 0 R >>", 21: b"<< /Y 20 0 R >>"})
                objects[10] = objects[10].replace(b"/Parent", b"/Resources %s /Parent" % resources)
                got = page_digests(pdf(objects))
                self.assertIsNone(got[0])
                self.assertEqual(got[1], page_digests(pdf(paper(b"one", b"two")))[1])
        form = page_digests(pdf(paper(b"one", notes=b"<< /Subtype /Widget /Rect [1 2 3 4] >>")))
        self.assertEqual(form, (None,))

    def test_a_page_with_a_font_of_the_machine_has_none_however_the_font_is_written(self):
        """What the machine puts in the place of a font may change between two builds. The kind of the font may stand in
        another object or be spelled with digits, and the place of its program may lead to nothing."""
        held, bare = b"<< /FontFile 5 0 R >>", b"<< /Flags 4 >>"
        font = b"<< /Type /Font /Subtype %s /BaseFont /F /FontDescriptor %s >>"
        below = b"<< /Type /Font /Subtype /Type0 /BaseFont /F /Encoding /Identity-H /DescendantFonts [%s] >>"
        letters = {
            "plain": font % (b"/Type1", bare),
            "spelled": font % (b"/Type#31", bare),
            "elsewhere": font % (b"20 0 R", bare),
            "nothing": font % (b"/Type1", b"<< /FontFile null >>"),
            "no stream": font % (b"/Type1", b"<< /FontFile 20 0 R >>"),
            "two": font % (b"/Type1", b"<< /FontFile null /FontFile2 5 0 R >>"),
            "no kind of program": font % (b"/Type1", b"<< /FontFile3 5 0 R >>"),
            "below": below % (font % (b"/CIDFontType2", bare)),
            "nothing below": below % b"",
            "no kind": b"<< /BaseFont /Helvetica >>",
        }
        for what, said in letters.items():
            for place in (b"/Font << /G %s >>", b"/ExtGState << /E << /Font [%s 9] >> >>"):
                with self.subTest(what, place=place):
                    tree = paper(b"one", b"two", more={20: b"/Type1"})
                    tree[10] = tree[10].replace(b"/Parent", b"/Resources << %s >> /Parent" % (place % said))
                    got = page_digests(pdf(tree))
                    self.assertEqual([page is None for page in got], [True, False])
        for said in (font % (b"/Type1", held), font % (b"/Type#31", held), below % (font % (b"/CIDFontType2", held))):
            self.assertNotIn(None, page_digests(pdf(paper(b"one", more={4: said}))))

    def test_a_file_whose_pages_are_found_by_hints_has_none(self):
        """In a PDF laid out for the web a renderer takes the pages from the hints of its first part, not from the tree
        of pages."""
        self.assertEqual(page_digests(pdf({7: b"<< /Linearized 1 /L 900 /O 10 /N 1 >>", **paper(b"one")})), ())

    def test_a_file_that_is_not_plainly_told_has_none_at_all(self):
        """Encrypted, no PDF, empty, or its pages in a circle."""
        tree = paper(b"one")
        for data in (
            b"",
            b"%PDF-1.4 stand-in",
            pdf(tree, extra=b"/Encrypt << /V 1 >>"),
            pdf({**tree, 2: tree[2].replace(b"[10 0 R]", b"[2 0 R]")}),
        ):
            self.assertEqual(page_digests(data), ())

    def test_a_damaged_file_never_shows_a_page_it_does_not_hold(self):
        """Whatever byte is changed, the answer is some digests or none, never an error; and a file cut short has no
        page that the whole one lacks."""
        rows = random.Random(1226)
        for write in (pdf, packed):
            whole = write(paper(b"one", b"two", notes=link(b"")))
            for _ in range(600):
                broken = bytearray(whole)
                broken[rows.randrange(len(whole))] = rows.randrange(256)
                self.assertIsInstance(page_digests(bytes(broken)), tuple)
                cut = page_digests(whole[: rows.randrange(len(whole))])
                self.assertLessEqual(set(cut) - {None}, set(page_digests(whole)))


class WhatALookMayTake(unittest.TestCase):
    """A small PDF that says little very often, or unpacks to very much, has no digest: the build waits for the look."""

    def test_a_small_file_that_costs_much_is_drawn(self):
        """Rows of places named again and again, blanks in the stream of the objects, a row wider than any memory, and
        one large font program for many fonts."""
        tree = paper(b"one")
        self.assertNotIn(None, page_digests(packed(tree)) or (None,))
        self.assertEqual(page_digests(packed(tree, again=8)), ())
        self.assertEqual(page_digests(packed(tree, blanks=8 << 20)), ())
        self.assertEqual(page_digests(packed(tree, columns=999_999_999_999)), ())
        about = b"<< /Type /FontDescriptor /FontName /ABCDEF+F /FontFile3 5 0 R >>"
        font = b"<< /Type /Font /Subtype /Type1 /BaseFont /ABCDEF+F /FontDescriptor %s >>" % about
        tree[5] = stream(zlib.compress(b"ABCDEF+F" + bytes(1 << 20)), b"/Subtype /Type1C /Filter /FlateDecode")
        for fonts, told in ((2, True), (40, False)):
            named = b" ".join(b"/G%d %s" % (number, font) for number in range(fonts))
            tree[10] = paper(b"one")[10].replace(b"/Parent", b"/Resources << /Font << %s >> >> /Parent" % named)
            self.assertEqual(page_digests(pdf(tree)) != (None,), told)

    def test_what_every_page_repeats_is_not_looked_at_for_ever(self):
        """The same 2,000 links on each of 200 pages: the first pages are told and the rest are drawn."""
        links = {900_000: b"[%s]" % b" ".join([b"900001 0 R"] * 2000), 900_001: link(b"/C [1 0 0]")}
        tree = paper(*[b"text"] * 200, more=links)
        got = page_digests(pdf({n: body.replace(b"/Annots []", b"/Annots 900000 0 R") for n, body in tree.items()}))
        self.assertEqual((len(got), got[0] is None, got[-1]), (200, False, None))

    def test_a_long_document_is_told_whole(self):
        """The allowance grows with the file."""
        got = page_digests(pdf(paper(*(b"page %d" % page for page in range(3000)), notes=link(b"/C [1 0 0]"))))
        self.assertEqual((len(got), got.count(None)), (3000, 0))


if __name__ == "__main__":
    unittest.main()
