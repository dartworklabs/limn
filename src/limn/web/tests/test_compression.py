"""limn.web.compression - which clients take a gzip answer, and the compressed bytes themselves.

Pure functions, no server. What the HTTP answers of the viewer's own files carry is checked in
src/limn/viewer/tests/test_viewer_files.py.

Run: uv run pytest -q src/limn/web/tests/test_compression.py
"""

import gzip
import random
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from limn.web.compression import accepts_gzip, gzip_body


class AcceptsGzip(unittest.TestCase):
    """The Accept-Encoding header read as RFC 9110 writes it; anything unclear is an uncompressed answer."""

    def test_a_client_that_names_gzip_takes_it(self):
        """The forms browsers and command line clients send."""
        for header in (
            "gzip",
            "gzip, deflate, br, zstd",
            "deflate, gzip;q=0.5",
            "GZIP",
            "x-gzip",
            "*",
            "br;q=1.0 ,\tgzip ; Q=0.001",
        ):
            with self.subTest(header):
                self.assertTrue(accepts_gzip([header]))

    def test_a_client_that_does_not_name_it_gets_plain_bytes(self):
        """No header, another coding, a zero weight, or a zero weight for everything unnamed."""
        for headers in ([], [""], ["identity"], ["br"], ["gzip;q=0"], ["gzip;q=0.000, br"], ["*;q=0"], ["gzipped"]):
            with self.subTest(headers):
                self.assertFalse(accepts_gzip(headers))

    def test_the_name_outweighs_the_star(self):
        """'*' speaks only for the codings the header does not name, in either order."""
        self.assertFalse(accepts_gzip(["*, gzip;q=0"]))
        self.assertFalse(accepts_gzip(["gzip;q=0, *"]))
        self.assertTrue(accepts_gzip(["*;q=0, gzip"]))

    def test_several_header_lines_read_as_one_list(self):
        """A proxy may split the list over lines; the lines mean what one line would."""
        self.assertTrue(accepts_gzip(["br", "gzip"]))
        self.assertFalse(accepts_gzip(["*", "gzip;q=0"]))

    def test_a_weight_that_is_not_one_is_a_refusal(self):
        """A weight outside 0-1 or no number at all is never taken as a yes."""
        for header in ("gzip;q=", "gzip;q=nan", "gzip;q=2", "gzip;q=-1", "gzip;q=1e0", "gzip;level=1"):
            with self.subTest(header):
                self.assertFalse(accepts_gzip([header]))

    def test_any_header_is_answered(self):
        """Generated lines built from the header's own pieces always give a yes or a no, never an error."""
        rng = random.Random(20261225)
        pieces = ["gzip", "x-gzip", "*", "br", ";", "q", "=", "0", "1", ".", ",", " ", "\t", "é", '"', "-", "nan"]
        for _ in range(3000):
            line = "".join(rng.choice(pieces) for _ in range(rng.randrange(12)))
            self.assertIn(accepts_gzip([line]), (True, False), line)


class GzipBody(unittest.TestCase):
    """The compressed form of a body."""

    def test_it_unpacks_to_the_body(self):
        """An empty body, a repetitive one and random bytes all come back whole."""
        for body in (b"", b"const a = 1;\n" * 5000, random.Random(1).randbytes(70000)):
            self.assertEqual(gzip.decompress(gzip_body(body)), body)

    def test_the_same_body_is_packed_once(self):
        """A second visit must not pay for the compression again: an equal body gets the very bytes made before."""
        first = gzip_body(b"let pins = [];\n" * 4000)
        self.assertIs(gzip_body(bytes(bytearray(b"let pins = [];\n" * 4000))), first)

    def test_clients_that_ask_at_once_wait_for_one_packing(self):
        """A server that just started gets a page's files asked for by several connections together."""
        body = b"let asked = 1;\n" * 4000
        real = gzip.compress

        def slowly(*args, **kwargs):
            """The packing of a large file: long enough for every client to have asked."""
            time.sleep(0.05)
            return real(*args, **kwargs)

        with (
            mock.patch.object(gzip, "compress", side_effect=slowly) as compress,
            ThreadPoolExecutor(8) as clients,
        ):
            packed = list(clients.map(gzip_body, [body] * 8, chunksize=1))
        self.assertEqual(compress.call_count, 1)
        self.assertEqual([gzip.decompress(p) for p in packed], [body] * 8)

    def test_the_body_itself_is_not_kept(self):
        """Every running server would hold the viewer's files once more, unpacked."""
        body = bytes(bytearray(b"let kept = 0;\n" * 4000))
        before = sys.getrefcount(body)
        gzip_body(body)
        self.assertEqual(sys.getrefcount(body), before)

    def test_only_the_last_bodies_are_kept(self):
        """A server whose files change under it (a development checkout) does not collect every edition."""
        first = gzip_body(b"edition 0")
        for k in range(1, 40):
            gzip_body(b"edition %d" % k)
        self.assertIsNot(gzip_body(b"edition 0"), first)

    def test_no_time_is_written_into_the_packed_form(self):
        """The header's time field is zero, so a restarted server packs a file to the same bytes."""
        self.assertEqual(gzip_body(b"const b = 2;\n" * 50)[4:8], bytes(4))


if __name__ == "__main__":
    unittest.main()
