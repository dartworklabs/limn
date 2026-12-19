"""A browser run of two LaTeX documents declared a translation pair, for the viewer's pair tests (test_viewer_pair.py).

PairDocsBase serves ms (본문, the source: the demo manuscript) and en (English, its translation: en/main.tex), each with
a one-page build whose PDF the viewer opens, and THIRD after them when a test class names one (a view-only PDF in no
pair). The server declares no pair: the document entries' pair is put in by a route patch of GET /api/docs and both
GET /api/meta reads (self.pair, one PairFacts per document, keys and values as spec §8 writes them), and GET /api/pair,
GET /api/pair-place and POST /api/pair-link are answered with canned JSON copied from spec §4 and §8 (place_answer,
pair_answer, the link switch changing self.pair); self.place, when set, is the pair-place answer instead,
self.lag_rows and self.lag_error, when set, are the lag list's rows (paged as the request asks) and its lag_error, and
the pins of GET /api/pins carry the pair places self.pin_pairs holds (by pin id). Every /api/pair* request is logged
(self.pair_requests). hold(page,
glob) holds the next request matching glob and returns a function that answers it later, as it would have been
answered then. self.role, when set, is the role both meta reads give the person (me.role), and while self.meta_down
holds the light meta poll gets no answer (the request fails as a lost connection does).

The pair helpers of the server's own tests (helpers_pairs.py, serve_pair) are another thing: they declare the pair on
the server and need no browser.
"""

import copy
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import helpers_figure
from helpers import blank_png, minimal_pdf, ps
from helpers_browser import BrowserBase, booted, settle, until, watch_idle

BUILD = "pages-20261218093000"  # the build on screen of both documents
SOURCE_FILE, TRANSLATION_FILE = "main.tex", "en/main.tex"
EN_TEX = (
    "\\documentclass{article}\n\\begin{document}\n"
    + "".join("Line %d of the English manuscript.\n" % i for i in range(3, 40))
    + "\\end{document}\n"
)
# The PDF on screen is open and drawn.
PDF_READY = "typeof VECTOR_PDF!=='undefined'&&!!VECTOR_PDF.doc&&!VECTOR_PDF.pumping&&!VECTOR_PDF.cur"
# The pair facts each document entry carries while the pair is linked from the start (no one switched it: no at, no by).
PAIR = {
    "ms": {"doc": "en", "role": "source", "linked": True, "lag_state": "ready", "lag_n": 1, "pair_rev": "1f3a9c0d2b47"},
    "en": {
        "doc": "ms",
        "role": "translation",
        "linked": True,
        "lag_state": "ready",
        "lag_n": 1,
        "pair_rev": "1f3a9c0d2b47",
    },
}
# Each document's side of the one paragraph pair the canned answers know: line 5 of the source, line 4 of the
# translation, and where each prints on its build.
SIDES = {
    "ms": {
        "ranges": [{"file": SOURCE_FILE, "lo": 5, "hi": 5}],
        "page": 1,
        "y": 0.29,
        "pdf_build": BUILD,
        "boxes": [{"page": 1, "frac": [0.1, 0.29, 0.8, 0.03]}],
    },
    "en": {
        "ranges": [{"file": TRANSLATION_FILE, "lo": 4, "hi": 4}],
        "page": 1,
        "y": 0.62,
        "pdf_build": BUILD,
        "boxes": [{"page": 1, "frac": [0.1, 0.62, 0.8, 0.03]}],
    },
}
# The lag list's one row (spec §8): the source paragraph changed after the translation's last commit.
LAG_ROW = {
    "why": "changed",
    "level": "block",
    "source": {"ranges": [{"file": SOURCE_FILE, "lo": 5, "hi": 5}], "head": "Line 5 of the demo manuscript."},
    "translation": {"ranges": [{"file": TRANSLATION_FILE, "lo": 4, "hi": 4}]},
    "since": {"commit": "a1b2c3d", "at": "2026-12-11T09:30:12+09:00"},
}
ALICE_BY = {"login": "alice@example.com", "name": "Alice Kim"}


def place_answer(doc: str, facts: Mapping[str, object]) -> dict[str, object]:
    """GET /api/pair-place's answer asked on document doc (spec §4): the block pair of SIDES, leaving doc's side for the
    partner's; level none and unlinked while the link is off."""
    partner = str(facts["doc"])
    if not facts["linked"]:
        return {"pair": partner, "linked": False, "level": "none", "reason": "unlinked"}
    return {
        "pair": partner,
        "linked": True,
        "level": "block",
        "how": "tokens",
        "from": copy.deepcopy(SIDES[doc]),
        "to": copy.deepcopy(SIDES[partner]),
    }


def pair_answer(
    facts: Mapping[str, object],
    offset: int,
    rows: Sequence[Mapping[str, object]] | None = None,
    error: str | None = None,
    limit: int = 200,
) -> dict[str, object]:
    """GET /api/pair's answer for a document whose pair is facts (spec §8): the facts, the bundle counts and the page of
    the lag list from offset - limit rows of rows (LAG_ROW alone when None) while the list is ready, none otherwise,
    with next_offset the next page's offset while rows are left -, and error as lag_error while it is unavailable."""
    listed = ([LAG_ROW] if rows is None else list(rows)) if facts["lag_state"] == "ready" else []
    more = offset + limit < len(listed)
    return {
        "pair": dict(facts),
        "blocks": {"block": 121, "group": 15, "section": 0},
        "lag_state": facts["lag_state"],
        "lag_n": facts["lag_n"],
        "lag_error": error if facts["lag_state"] == "unavailable" else None,
        "lag": copy.deepcopy(listed[offset : offset + limit]),
        "offset": offset,
        "next_offset": offset + limit if more else None,
    }


class EntriesPatch:
    """A Playwright route whose fulfil puts each document entry's pair (pairs, by key) into the JSON body the handler
    answered - its `docs` list; an entry of a key pairs does not name is left as it is - and role, when given, as the
    person's role of a body that names the person (`me`)."""

    def __init__(self, route, pairs: Mapping[str, Mapping[str, object]], role: str | None = None):
        """Wrap route; pairs holds the pair of each paired document by key, role the person's role (None: as answered)."""
        self._route, self._pairs, self._role = route, pairs, role

    def __getattr__(self, name):
        """Everything but fulfill is the route's own (forward() reads its request)."""
        return getattr(self._route, name)

    def fulfill(self, status, headers, body):
        """Fulfil the route with the handler's JSON answer, the pairs put in its entries."""
        data = json.loads(body)
        for entry in data.get("docs") or []:
            if entry.get("key") in self._pairs:
                entry["pair"] = copy.deepcopy(dict(self._pairs[entry["key"]]))
        if self._role and isinstance(data.get("me"), dict):
            data["me"]["role"] = self._role
        self._route.fulfill(status=status, headers=headers, body=json.dumps(data))


class PinsPatch:
    """A Playwright route whose fulfil puts each pin's pair place (pairs, by pin id) into the pin list the handler
    answered (GET /api/pins), as the server sends it for a line pin of a linked pair (spec §5); a pin pairs does not name
    is left as it is."""

    def __init__(self, route, pairs: Mapping[int, Mapping[str, object]]):
        """Wrap route; pairs holds the pair place of each paired pin by id."""
        self._route, self._pairs = route, pairs

    def __getattr__(self, name):
        """Everything but fulfill is the route's own (forward() reads its request)."""
        return getattr(self._route, name)

    def fulfill(self, status, headers, body):
        """Fulfil the route with the handler's answer, the pair places put in its pins when it is a list."""
        data = json.loads(body) if status == 200 else None
        if isinstance(data, list):
            for pin in data:
                if isinstance(pin, dict) and pin.get("id") in self._pairs:
                    pin["pair"] = copy.deepcopy(dict(self._pairs[pin["id"]]))
            body = json.dumps(data)
        self._route.fulfill(status=status, headers=headers, body=body)


def put_build(doc) -> None:
    """Put the one-page build BUILD of doc on screen with its one-page PDF copy, so the viewer opens the PDF."""
    folder = Path(doc.dir) / BUILD
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "page-1.png").write_bytes(blank_png(1275, 1650))
    (folder / doc.pdf_name).write_bytes(minimal_pdf("main"))
    (Path(doc.dir) / "pages.cur").write_text(folder.name)
    (Path(doc.dir) / "built_at.txt").write_text("2026-12-18 09:30:00")
    (Path(doc.dir) / "head.txt").write_text("abc1234")


class PairDocsBase(BrowserBase):
    """BrowserBase serving ms and en as a linked translation pair through the route (see the module docstring), and THIRD
    after them when set (a `--doc` spec of a view-only PDF, `key=Name:file.pdf`)."""

    THIRD: str | None = None

    def setUp(self):
        """The two LaTeX documents with their builds, THIRD with one page, the pair linked from the start, no request
        logged, no refusal set for the link switch, the pair place as place_answer gives it, no pin with a pair place,
        the person's role as the server answers it and the light poll answered."""
        super().setUp()
        src = ps.APP.C.src
        (src / "en").mkdir(exist_ok=True)
        (src / TRANSLATION_FILE).write_text(EN_TEX, encoding="utf-8")
        specs = ["ms=본문:" + SOURCE_FILE, "en=English:" + TRANSLATION_FILE]
        if self.THIRD:
            name = self.THIRD.rsplit(":", 1)[1]
            (src / name).write_bytes(minimal_pdf(name.split(".")[0]))
            specs.append(self.THIRD)
        docs = helpers_figure.startup_documents.make_docs(specs, src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        for doc in docs[:2]:
            put_build(doc)
        if self.THIRD:
            (helpers_figure.viewer_build(docs[2], helpers_figure.BUILD1) / "page-2.png").unlink()
        self.pair: dict[str, dict[str, object]] = copy.deepcopy(PAIR)
        self.pair_requests: list[str] = []
        self.link_refusal: tuple[int, dict[str, object]] | None = None
        self.place: dict[str, object] | None = None
        self.lag_rows: list[dict[str, object]] | None = None
        self.lag_error: str | None = None
        self.pin_pairs: dict[int, dict[str, object]] = {}
        self.role: str | None = None
        self.meta_down = False

    def route(self, route):
        """The pair paths answered here (answer_pair), the document lists patched with self.pair (and self.role), the pin
        list with self.pin_pairs, the light meta poll failed while self.meta_down holds, the rest as BrowserBase routes
        them."""
        u = urlparse(route.request.url)
        if u.netloc == "viewer.test" and u.path.startswith("/api/pair"):
            self.pair_requests.append(u.path + ("?" + u.query if u.query else ""))
            return self.answer_pair(route)
        if self.meta_down and u.netloc == "viewer.test" and u.path == "/api/meta" and "light=1" in u.query:
            return route.abort("internetdisconnected")
        if u.netloc == "viewer.test" and u.path in ("/api/docs", "/api/meta"):
            return self.forward(EntriesPatch(route, self.pair, self.role))
        if u.netloc == "viewer.test" and u.path == "/api/pins":
            return self.forward(PinsPatch(route, self.pin_pairs))
        return super().route(route)

    def answer_pair(self, route) -> None:
        """Answer a pair path from self.pair: GET /api/pair (pair_answer of self.lag_rows and self.lag_error, a page as
        long as the request's limit), GET /api/pair-place (self.place when set, else place_answer), and POST
        /api/pair-link, which answers self.link_refusal when set and otherwise switches the pair as Alice, giving it a new
        pair_rev, and answers the asked document's facts. A document in no pair is 404 no_pair."""
        rq = route.request
        u = urlparse(rq.url)
        query = parse_qs(u.query)
        body = json.loads(rq.post_data or "{}") if rq.method == "POST" else {}
        doc = str(body.get("doc") or (query.get("doc") or ["ms"])[0])
        if doc not in self.pair:
            return self.reply(route, 404, {"error": "짝에 든 문서가 아닙니다", "reason": "no_pair"})
        if u.path == "/api/pair":
            offset, limit = int((query.get("offset") or ["0"])[0]), int((query.get("limit") or ["200"])[0])
            answer = pair_answer(self.pair[doc], offset, self.lag_rows, self.lag_error, limit)
            return self.reply(route, 200, answer)
        if u.path == "/api/pair-place":
            return self.reply(route, 200, self.place if self.place is not None else place_answer(doc, self.pair[doc]))
        if self.link_refusal is not None:
            return self.reply(route, *self.link_refusal)
        self.switch_link(bool(body["linked"]), ALICE_BY)
        return self.reply(route, 200, self.pair[doc])

    def switch_link(self, linked: bool, by: Mapping[str, str] | None) -> None:
        """Switch the pair's link as `by` would (None: as it was from the start), elsewhere than the page: both entries
        change, with a new pair_rev, a lag list ready again when on and off when off."""
        revision = "%012x" % (int(str(self.pair["ms"]["pair_rev"]), 16) + 1)
        for facts in self.pair.values():
            facts.update(linked=linked, pair_rev=revision)
            if linked:
                facts.update(lag_state="ready", lag_n=1)
            else:
                facts.update(lag_state="off", lag_n=None)
            if by is None:
                facts.pop("at", None)
                facts.pop("by", None)
            else:
                facts.update(at="2026-12-18 14:02:11", by=dict(by))

    def reply(self, route, status: int, data: Mapping[str, object]) -> None:
        """Fulfil route with status and data as JSON."""
        route.fulfill(status=status, headers={"content-type": "application/json"}, body=json.dumps(data))

    def hold(self, page, glob: str | Callable[[str], bool]) -> Callable[[], None]:
        """Hold the next request on page matching glob - a URL glob, or a predicate of the URL - (a later one goes on as
        usual); the function returned waits for it to come, then answers it as this run would answer it then. Do not
        settle() while one is held: settle waits for every fetch in flight."""
        held = []

        def catch(route):
            """Keep the first request; pass any later one on."""
            if held:
                return route.fallback()
            held.append(route)

        page.route(glob, catch)

        def release() -> None:
            """Answer the held request once it has come."""
            until(page, lambda: page.evaluate("1") and held)
            self.route(held[0])

        return release

    def view(self, dev=None, doc="ms", lang="ko"):
        """The viewer on dev (a 1400x850 window by default) with document doc on screen, its PDF drawn, booted and
        settled; first-visit hints are seen. Every page error fails the test."""
        prefs = {"coach": {"touch": 1, "mouse": 1, "sel": 1, "side": 1}, "lastDoc": doc}
        context = self.browser.new_context(**(dev or {"viewport": {"width": 1400, "height": 850}}))
        self.addCleanup(context.close)
        context.add_init_script(
            "try{if(!sessionStorage.getItem('__t')){sessionStorage.setItem('__t','1');"
            "localStorage.setItem('pinPrefs',%s);}}catch(e){}" % json.dumps(json.dumps(prefs))
        )
        watch_idle(context)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", self.route)
        page.goto("http://viewer.test/?lang=%s" % lang)
        page.wait_for_function(booted(0), timeout=20000)
        page.wait_for_function("DOC===%s" % json.dumps(doc), timeout=20000)
        page.wait_for_function(PDF_READY, timeout=20000)
        settle(page)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        return page
