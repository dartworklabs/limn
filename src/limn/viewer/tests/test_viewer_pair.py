"""The translation pair in the real viewer (docs/handbook/viewer.md §여러 문서 전환): the document entries' pair facts,
read on boot and on each light poll, and what a moved pair_rev does.

PairDocsBase (tests/support/helpers_pair.py) serves ms and en as a linked pair through the route, with canned pair
answers copied from the spec's JSON; the plain BrowserBase run has one document in no pair.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py
"""

import json

from helpers_browser import BrowserBase, settle, until
from helpers_pair import PAIR, PairDocsBase, place_answer

# Every request whose path is a pair path.
PAIR_PATH = "/api/pair"


class PairPoll(PairDocsBase):
    """The light poll keeps each document entry's pair; a new pair_rev forgets the remembered pair place, counts a pair
    touch and reads the pins again."""

    def test_a_new_pair_rev_forgets_the_remembered_answer(self):
        """The link switched off elsewhere while this tab remembers a pair place: the next light poll holds the new pair
        facts, the remembered place is gone and the pins are read again; switching to en then asks no pair path."""
        page = self.view()
        self.assertEqual(page.evaluate("docInfo('ms').pair"), PAIR["ms"])
        page.evaluate("clearInterval(LIGHT_TIMER)")  # the poll below is the only one
        page.evaluate(
            "rememberPlace('1 0.400 0.300 x 1f3a9c0d2b47','ms',%s)" % json.dumps(place_answer("ms", PAIR["ms"]))
        )
        touches = page.evaluate("PAIR_TOUCHES")
        pin_reads = []
        page.on("request", lambda r: pin_reads.append(r.url) if "/api/pins?" in r.url else None)
        self.switch_link(False, {"login": "bob@example.com", "name": "Bob Park"})
        page.evaluate("pollLight()")
        until(page, "PAIR_MEMO===null")
        settle(page)
        self.assertEqual(page.evaluate("docInfo('ms').pair"), self.pair["ms"])
        self.assertEqual(page.evaluate("docInfo('en').pair.linked"), False)
        self.assertEqual(page.evaluate("PAIR_TOUCHES"), touches + 1)
        self.assertEqual(len(pin_reads), 1, pin_reads)
        self.pair_requests.clear()
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.assertEqual(self.pair_requests, [])

    def test_the_same_pair_rev_reads_no_pins(self):
        """A light poll whose pair facts did not move keeps the remembered place and reads no pins."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("rememberPlace('k','ms',%s)" % json.dumps(place_answer("ms", PAIR["ms"])))
        pin_reads = []
        page.on("request", lambda r: pin_reads.append(r.url) if "/api/pins?" in r.url else None)
        page.evaluate("pollLight()")
        settle(page)
        self.assertEqual(page.evaluate("PAIR_MEMO && PAIR_MEMO.key"), "k")
        self.assertEqual(pin_reads, [])


class PairPollUnpaired(BrowserBase):
    """An instance with no pair asks no pair path."""

    def setUp(self):
        """BrowserBase's run, with every request the page makes logged."""
        super().setUp()
        self.requests: list[str] = []

    def route(self, route):
        """Log the request, then route it as BrowserBase does."""
        self.requests.append(route.request.url)
        return super().route(route)

    def test_an_unpaired_instance_sends_no_pair_request(self):
        """Boot and five seconds of the plain viewer - a light poll and the timer's own - send no request to a pair
        path, and its document has no pair."""
        page = self.open(0)
        page.evaluate("pollLight()")
        page.wait_for_timeout(5000)
        settle(page)
        self.assertGreaterEqual(sum("light=1" in url for url in self.requests), 2, self.requests)
        self.assertEqual([url for url in self.requests if PAIR_PATH in url], [])
        self.assertEqual(page.evaluate("(docInfo(DOC)||{}).pair===undefined"), True)
