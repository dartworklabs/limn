"""The viewer reached under a base path (docs/handbook/viewer.md §바탕 경로): several papers on one origin, each at
/p/<id>/ behind a front server that takes that path off before the paper's own server sees the request.

PaperPage reads the page, the script of a page of another version and the refused page as the server writes them, with a
base and without. The browser tests stand a small front server (Front) before two real servers of two papers, in a
secure context, and read every address the browser asked for at the front - what left a paper's path is seen there
whoever asked: the page, its workers or its service worker.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_base_path.py
"""

import http.client
import json
import re
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from limn.administration import serve_documents as startup_documents
from limn.viewer import assemble
from limn.viewer.page_again_answer import PAGE_AGAIN, page_again
from limn.web.errors import HTTPError, error_page_html

from helpers import PAGE, UI_EN, ApplicationFixture, blank_png, page_for, ps, run_config
from helpers_access import ALICE
from helpers_browser import DEMO_TEX, ChromiumTestCase
from helpers_figure import BUILD1, viewer_build
from helpers_live import PDF_WORDS, VIEWPORT, LiveTab, two_page_pdf

BASE = "/p/deep-nets"
# What the page stores under one name for every paper of the origin: the reader's taste and language.
SHARED_NAMES = {"pinPrefs", "limnLang", "limnLanguageMenu"}
NOTES = """# 노트

첫 줄의 식 $a^2 + b^2$ 과 그림 ![그림](figs/one.png)

```mermaid
flowchart LR
    A[검토] --> B[배포]
```
"""
# Every name the browser stores anything under for this origin, from any page of it.
STORED_NAMES = """async () => [
  ...Object.keys(localStorage), ...Object.keys(sessionStorage), ...(await caches.keys()),
  ...(await indexedDB.databases()).map(db => db.name)]"""
SCOPES = "async () => (await navigator.serviceWorker.getRegistrations()).map(r => new URL(r.scope).pathname).sort()"
WORDS_DRAWN = "!!document.querySelector('#md .katex')&&!!document.querySelector('#md .md-diagram > svg')"


class PaperPage(unittest.TestCase):
    """What the server writes itself, with a base and without one."""

    def test_every_file_the_page_loads_is_below_the_base_and_only_the_way_back_is_not(self):
        page = assemble.run_page(PAGE, "Demo", "#1d4ed8", None, BASE)
        addresses = re.findall(r'\s(?:href|src)="(/[^"]*)"', page)
        self.assertEqual([found for found in addresses if not found.startswith(BASE + "/")], ["/", "/"])
        self.assertIn(BASE + "/viewer.js?v=", page)
        self.assertRegex(page, r'<html [^>]*data-base="%s"' % BASE)
        self.assertIn('id="nav-papers"', page)
        self.assertIn('id="crumb-papers"', page)
        self.assertNotIn("update-check", page.split("<script src=")[0].split("</style>")[1])
        self.assertNotIn("-base-->", page)

    def test_without_a_base_the_page_says_nothing_of_one(self):
        page = page_for("Demo", "#1d4ed8")
        self.assertEqual(page, assemble.run_page(PAGE, "Demo", "#1d4ed8", None, ""))
        for absent in ('data-base="', "-base-->", 'id="nav-papers"', 'id="crumb-papers"'):
            self.assertNotIn(absent, page)
        self.assertIn('id="update-check"', page)
        self.assertIn('<script src="/viewer.js?v=', page)

    def test_the_parse_worker_imports_its_library_below_the_base(self):
        files = ps.read_viewer()
        served = assemble.serve_viewer(files, "Demo", "#1d4ed8", None, BASE)
        self.assertIn("from '%s/vendor/markdown-it/" % BASE, served.md_worker)
        self.assertEqual(assemble.serve_viewer(files, "Demo", "#1d4ed8", None).md_worker, files.md_worker)

    def test_a_page_of_another_version_loads_again_and_remembers_it_for_its_own_paper(self):
        again = page_again(BASE).body.decode()
        self.assertIn("script.src = '%s/viewer.js'" % BASE, again)
        self.assertEqual(again.count("'limnPageAgain%s'" % BASE), 2)
        self.assertEqual(page_again().body.decode(), PAGE_AGAIN)

    def test_a_refused_page_links_to_itself_in_the_other_language(self):
        refusal = HTTPError(403, "x", reason="not_member")
        page = error_page_html(refusal, "ko", UI_EN, BASE)
        self.assertIn('<a href="%s/?lang=en">' % BASE, page)
        self.assertIn("location.replace('%s/?lang='+s)" % BASE, page)
        self.assertIn('<a href="/?lang=en">', error_page_html(refusal, "ko", UI_EN))


class Front(BaseHTTPRequestHandler):
    """The front server: GET / is the list of papers, /p/<id>/… goes to that paper's server with /p/<id> taken off and
    the person's identity put on. Everything asked for is noted in asked as (path, status)."""

    papers: dict[str, int]  # id -> its server's port
    asked: list[tuple[str, int]]
    away: threading.Event  # no browser reaches the front (LiveTab.cut_off)

    def log_message(self, format, *args):
        """Nothing on the test's output."""

    def _answer(self):
        """One request passed on, or answered here."""
        if self.away.is_set():
            self.close_connection = True
            return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        found = re.match(r"/p/([a-z0-9-]{1,40})(/.*)", self.path)
        if not found or found[1] not in self.papers:
            home = self.path == "/"
            self._send(200 if home else 404, {"Content-Type": "text/html"}, b"<title>papers</title>" if home else b"")
            return
        paper = http.client.HTTPConnection("127.0.0.1", self.papers[found[1]], timeout=30)
        try:
            paper.request(self.command, found[2], body or None, {**dict(self.headers.items()), **ALICE})
            answer = paper.getresponse()
            kept = {k: v for k, v in answer.getheaders() if k.lower() not in ("connection", "transfer-encoding")}
            self._send(answer.status, kept, answer.read())
        finally:
            paper.close()

    do_GET = do_POST = _answer

    def _send(self, status, headers, body):
        """Answer, and note what was asked."""
        self.asked.append((self.path, status))
        self.send_response(status)
        for name, value in headers.items():
            if name.lower() not in ("content-length", "date", "server"):
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class PapersBase(ChromiumTestCase):
    """Two papers, a and b, each with its own manuscript, state folder, server and base path, behind one Front. They
    share a label and the names of their documents (ms, the LaTeX manuscript, and nt, a Markdown note), so nothing but
    the base path tells what belongs to which."""

    LOCALE = "ko-KR"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out_of_reach = threading.Event()
        self.apps = {name: self.paper(Path(folder.name).resolve() / name, name) for name in ("a", "b")}
        ports = {
            name: self.serve(type("Paper", (ps.Handler,), {"app": app.web}), ps.Server)
            for name, app in self.apps.items()
        }
        self.front = type("PapersFront", (Front,), {"papers": ports, "asked": [], "away": self.out_of_reach})
        self.origin = "http://127.0.0.1:%d" % self.serve(self.front, ThreadingHTTPServer)

    def serve(self, handler, server):
        """handler's server on a port of its own until the test ends -> the port."""
        httpd = server(("127.0.0.1", 0), handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd.server_address[1]

    def paper(self, root, name):
        """A paper's application under /p/<name>, its manuscript built and its owner ALICE."""
        source, state = root / "ms", root / "state"
        (source / "figs").mkdir(parents=True)
        state.mkdir()
        (source / "main.tex").write_text(DEMO_TEX, encoding="utf-8")
        (source / "notes.md").write_text(NOTES, encoding="utf-8")
        (source / "figs" / "one.png").write_bytes(blank_png(40, 20))
        config = replace(run_config(source, source / "main.tex", state, label="Demo"), base="/p/" + name)
        viewer = ps.serve_viewer(ps.read_viewer(), config.label, config.accent, config.ui_lang, config.base)
        app = ApplicationFixture(config, ps.new_runtime(viewer))
        docs = startup_documents.make_docs(["ms=본문:main.tex", "nt=노트:notes.md"], source, app.C.paths)
        assert isinstance(docs, list), docs
        app.set_docs(docs)
        app.init_seq()
        (viewer_build(docs[0], BUILD1) / docs[0].pdf_name).write_bytes(two_page_pdf(PDF_WORDS))
        owner = {"login": ALICE["Tailscale-User-Login"], "name": ALICE["Tailscale-User-Name"], "role": "owner"}
        app.C.people_file.write_text(json.dumps({"version": 1, "people": [owner]}), encoding="utf-8")
        return app

    def visit(self, path, **options):
        """A new browser context and its page, opened at path and under the control of that paper's worker: a LiveTab."""
        context = self.browser.new_context(
            **{"viewport": VIEWPORT, "bypass_csp": True, "locale": self.LOCALE, **options}
        )
        self.addCleanup(context.close)
        tab = LiveTab(self, context, context.new_page())
        tab.page.set_default_timeout(20000)
        tab.page.on("pageerror", lambda e: tab.errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(tab.errors, []))
        self.go(tab, path)
        tab.wait_controlled()
        return tab

    def go(self, tab, path):
        """The tab opens path, as a link to it does, and draws."""
        tab.page.goto(self.origin + path, wait_until="domcontentloaded")
        tab.wait_drawn()

    def pin(self, name, note):
        """A pin of the paper `name`, made by an agent on the server's machine -> its number."""
        port = self.front.papers[name]
        agent = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        body = {"doc": "ms", "file": str(self.apps[name].C.main), "lo": 5, "hi": 5, "note": note}
        agent.request("POST", "/api/pin", json.dumps(body), {"Content-Type": "application/json", **ALICE})
        answer = agent.getresponse()
        said = json.loads(answer.read())
        agent.close()
        self.assertEqual(answer.status, 200, said)
        return said["id"]


class OneOrigin(PapersBase):
    """What two papers of one origin ask for and what they keep."""

    def test_nothing_the_viewer_asks_for_leaves_its_paper(self):
        """A visit that draws the PDF, a note with a formula, a diagram and a picture of the manuscript, keeps the paper
        for offline use and reads the changes: every request is below /p/a/ and answered, and the worker's scope is
        that path."""
        tab = self.visit("/p/a/")
        tab.page.evaluate("async () => await switchDoc('nt')")
        tab.wait_for(WORDS_DRAWN)
        tab.wait_for("[...document.querySelectorAll('#md img')].some(i => i.naturalWidth > 0)")
        tab.page.evaluate("async () => await switchDoc('ms')")
        tab.wait_drawn()
        tab.page.evaluate("async () => await offlinePrepare()")
        tab.page.evaluate("setViewMode('revisions')")
        tab.wait_for("REVISION_VIEW.rowsDoc==='ms'||!!document.querySelector('#revision-list').textContent")
        asked = list(self.front.asked)
        self.assertEqual([path for path, _ in asked if not path.startswith("/p/a/")], [])
        self.assertEqual([found for found in asked if found[1] == 404], [])
        files = {path.split("?")[0][len("/p/a") :] for path, _ in asked}
        for path in (
            "/viewer.js",
            "/sw.js",
            "/pdf",
            "/md-parse.mjs",
            "/vendor/markdown-it/markdown-it.esm.min.mjs",
            "/vendor/pdfjs/pdf.min.mjs",
            "/vendor/pdfjs/pdf.worker.min.mjs",
            "/vendor/katex/katex.mjs",
            "/vendor/katex/katex.css",
            "/vendor/mermaid/worker.mjs",
            "/vendor/pretendard/pretendard.css",
            "/api/meta",
            "/api/asset",
            "/api/revisions",
        ):
            self.assertIn(path, files)
        self.assertTrue([path for path in files if path.startswith("/pages/")], files)
        self.assertEqual(tab.page.evaluate(SCOPES), ["/p/a/"])

    def test_two_papers_keep_their_drafts_marks_and_cursors_apart(self):
        """One tab writes in a, goes to b and comes back: b opens with no draft, no cursor and no last document of a's,
        and a has its own again. Every name stored is a paper's own or one of those the papers share on purpose."""
        tab = self.visit("/p/a/")
        tab.page.evaluate("async () => await switchDoc('nt')")
        tab.page.locator("#md [data-line='3']").first.click()
        tab.wait_for("COMPOSE.current&&COMPOSE.current.lo>0")
        tab.page.fill(tab.NOTE_FIELD, "a's draft")
        tab.page.evaluate("putNotifyCursor(41)")
        tab.page.evaluate("seenSave({docs: {ms: {ver: 'a', rev: 'a'}}}); savePrefs({order: 'page'})")
        self.go(tab, "/p/b/")
        tab.wait_controlled()
        tab.wait_for("DRAFT.ready")
        self.assertEqual(tab.page.evaluate("DOC"), "ms")
        self.assertFalse(tab.page.evaluate("!!COMPOSE.current"), "b opened with a's selection")
        self.assertEqual(tab.page.evaluate("$('#note').value"), "")
        self.assertNotEqual(tab.page.evaluate("notifyCursor()"), 41)
        self.assertNotEqual(tab.page.evaluate("(seenDoc('ms') || {}).ver"), "a")
        self.assertEqual(tab.page.evaluate("prefs().order"), "page")
        tab.page.evaluate("putNotifyCursor(7)")
        tab.page.goto(self.origin + "/p/a/", wait_until="domcontentloaded")
        tab.wait_for("DOC==='nt'&&!!COMPOSE.current")
        self.assertEqual(tab.page.evaluate("$('#note').value"), "a's draft")
        self.assertEqual(tab.page.evaluate("notifyCursor()"), 41)
        names = set(tab.page.evaluate(STORED_NAMES))
        self.assertEqual({name for name in names if not name.endswith(("/p/a", "/p/b"))} - SHARED_NAMES, set())
        for own in ("pinNotifyCursor", "limnSeen", "limnOffline", "limn-offline-v1", "pinPrefs"):
            self.assertLessEqual({own + "/p/a", own + "/p/b"}, names)
        self.assertEqual(tab.page.evaluate(SCOPES), ["/p/a/", "/p/b/"])

    def test_two_papers_opened_again_with_no_network_each_have_their_own_page_and_queue(self):
        """Both visited, then cut off: a pin written in a waits in a's queue alone, and each path opens its own paper
        from its own copies."""
        tab = self.visit("/p/a/")
        self.go(tab, "/p/b/")
        tab.wait_controlled()
        for name in ("a", "b"):
            self.go(tab, "/p/%s/" % name)
            tab.page.evaluate("async () => await offlinePrepare()")
        tab.cut_off()
        self.go(tab, "/p/a/")
        tab.wait_for("offlineNow()")
        tab.pin_offline("written in a")
        self.go(tab, "/p/b/")
        self.assertEqual(tab.page.evaluate("document.documentElement.dataset.base"), "/p/b")
        self.assertEqual(tab.queued(), 0)
        self.go(tab, "/p/a/")
        self.assertEqual(tab.page.evaluate("document.documentElement.dataset.base"), "/p/a")
        self.assertEqual(tab.queued(), 1)


class PaperControls(PapersBase):
    """What the viewer shows with a base path alone."""

    PHONES = ((320, 640), (344, 882), (390, 844))
    # The bar's first control: the arrow where the bar does not name the paper, the outline's button where it does.
    FIRST = {1440: "nav-toc-toggle"}
    PHONE_BAR = ["nav-papers", "phone-doc", "view-switch", "doc-search", "btn-split", "btn-settings"]
    # The nav bar's drawn children from the left: [id, left, right] in whole pixels, and the bar's own width.
    BAR = """() => {
      const bar = document.querySelector('#doc-nav'), drawn = [...bar.children].filter(e => e.getClientRects().length);
      return [drawn.map(e => { const r = e.getBoundingClientRect(); return [e.id, Math.round(r.left), Math.round(r.right)]; }),
        window.innerWidth];
    }"""

    def test_the_way_back_opens_the_list_of_papers(self):
        tab = self.visit("/p/a/")
        for shown, hidden, width, height in (
            ("#crumb-papers", "#nav-papers", 1440, 900),
            ("#nav-papers", "#crumb-papers", 390, 844),
        ):
            with self.subTest(width=width):
                tab.page.set_viewport_size({"width": width, "height": height})
                link = tab.page.locator(shown)
                link.wait_for(state="visible")
                self.assertTrue(tab.page.locator(hidden).is_hidden())
                self.assertEqual(link.get_attribute("aria-label"), "논문 목록으로")
                link.click()
                tab.page.wait_for_url(self.origin + "/")
                self.assertEqual(tab.page.title(), "papers")
                tab.page.go_back()
                tab.wait_drawn()

    def test_a_desktop_s_bar_reads_as_a_path(self):
        """The logo, [논문], a mark and the paper's name, with the outline's button before them and the name whole."""
        tab = self.visit("/p/a/")
        placed = tab.page.evaluate("""() => ['#nav-toc-toggle', '#paper-identity-mark', '#crumb-papers', '#crumb-papers + .ic',
            '#paper-identity > :last-child'].map(s => { const r = document.querySelector(s).getBoundingClientRect();
              return [r.left, r.right, (r.top + r.bottom) / 2]; })""")
        for before, after in zip(placed, placed[1:], strict=False):
            self.assertLessEqual(before[1], after[0] + 0.01, placed)
            self.assertAlmostEqual(before[2], after[2], delta=1, msg=str(placed))
        name = tab.page.locator("#paper-identity > :last-child")
        self.assertFalse(name.evaluate("e => e.scrollWidth > e.clientWidth"))

    def test_the_bar_keeps_every_control_beside_the_way_back(self):
        """In both languages, on phones, a short landscape screen and a tablet, and with a mouse on a desktop: the link
        stands first and each control starts where the one before it ends, inside the screen. A phone's row keeps each of
        its controls, a finger's width every one; the two views are drawn as icons where their words do not fit."""
        touch = {"is_mobile": True, "has_touch": True}
        for lang in ("ko", "en"):
            tab = self.visit("/p/a/?lang=" + lang, viewport={"width": 320, "height": 640}, **touch)
            for width, height in (*self.PHONES, (844, 390), (820, 1180)):
                with self.subTest(lang=lang, width=width, height=height):
                    drawn = self.bar(tab, width, height)
                    box = tab.page.locator("#nav-papers").bounding_box()
                    self.assertGreaterEqual(min(box["width"], box["height"]), 44, box)
                    if width < 400:
                        self.assertEqual([name for name, _, _ in drawn], self.PHONE_BAR)
                        self.assertGreaterEqual(min(right - left for _, left, right in drawn), 44, drawn)
                        named = tab.page.get_by_role(
                            "button", name={"ko": "변경사항", "en": "Changes"}[lang], exact=True
                        )
                        self.assertEqual(named.first.get_attribute("id"), "view-revisions")
            tab.context.close()
            with self.subTest(lang=lang, width=1440):
                self.bar(self.visit("/p/a/?lang=" + lang), 1440, 900)

    def bar(self, tab, width, height):
        """The nav bar's drawn controls at this screen size, checked to stand one after the other inside the screen."""
        tab.page.set_viewport_size({"width": width, "height": height})
        tab.page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        drawn, inner = tab.page.evaluate(self.BAR)
        self.assertEqual(inner, width, "the page is wider than the screen")
        self.assertEqual(drawn[0][0], self.FIRST.get(width, "nav-papers"))
        self.assertGreaterEqual(drawn[0][1], 0)
        self.assertLessEqual(drawn[-1][2], width, drawn)
        for before, after in zip(drawn, drawn[1:], strict=False):
            self.assertLessEqual(before[2], after[1], drawn)
        return drawn

    def test_an_open_pin_copies_a_request_that_names_the_paper(self):
        """[에이전트에 부탁] copies the paper's address and the pin's number in the viewer's language."""
        number = self.pin("a", "문장을 줄여 줘")
        said = {
            "ko": "%s/p/a/ 의 %d번 핀을 처리해 줘 (방법은 `limn skill` 실행, limn이 없으면 https://github.com/dartworklabs/limn)",
            "en": "Please handle pin #%d at %s/p/a/ (run `limn skill` to see how; without limn: https://github.com/dartworklabs/limn)",
        }
        for lang, filled in (("ko", (self.origin, number)), ("en", (number, self.origin))):
            with self.subTest(lang=lang):
                tab = self.visit("/p/a/?lang=" + lang, permissions=["clipboard-read", "clipboard-write"])
                card = tab.page.locator('.pin.card[data-id="%d"]' % number)
                card.locator(".b-ask").click()
                tab.wait_for("!!document.querySelector('.b-ask.copied')")
                self.assertEqual(tab.page.evaluate("navigator.clipboard.readText()"), said[lang] % filled)

    def test_who_may_come_in_is_decided_on_the_list_and_no_update_is_offered(self):
        """One list of people holds for every paper, so an owner is led to it instead of a screen of this paper."""
        tab = self.visit("/p/a/")
        tab.page.click("#btn-settings")
        self.assertEqual(tab.page.locator("#update-check, #update-panel").count(), 0)
        self.assertIn("사람", tab.page.locator("#m-access").inner_text())
        tab.page.click("#m-access")
        tab.page.wait_for_url(self.origin + "/#people")
        self.assertEqual([path for path, _ in self.front.asked if "/api/update" in path], [])


if __name__ == "__main__":
    unittest.main()
