"""The packaged viewer serves its ordered stylesheets inline and its prebuilt classic script from the same origin.

The Node build checks module reachability and bundle freshness. These tests also check the syntax of the served
scripts and individual modules when Node is available.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_files.py
"""

import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from limn.viewer import assemble
from limn.viewer.page_again_answer import PAGE_AGAIN

from helpers import (
    HTML,
    SCRIPT,
    SW_JS,
    VIEWER,
    VIEWER_FILES,
    Base,
    page_for,
    req,
    run_node,
    split_resp,
    sq,
    viewer_css,
    viewer_modules,
)
from helpers_js import inline_scripts, strip_results

PARSE_ALL = """
const vm = require('node:vm');
const { scripts, module } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const errors = [];
scripts.forEach((code, i) => {
  try {
    module ? new vm.SourceTextModule(code, { identifier: 'script-' + i }) : new vm.Script(code);
  } catch (error) {
    errors.push('script ' + i + ': ' + error.stack);
  }
});
process.stdout.write(JSON.stringify(errors));
"""


def script_errors(scripts: list[str], module: bool = False) -> list[str] | None:
    """Every script of scripts read by node's own parser, and none run - as a classic script, or as an ES module when
    module is set: the error text of each that fails ([] = all parse). None when node is not installed. One node reads
    them all; one for each of the viewer's 250 modules took longer than any other test of the viewer's text."""
    node = shutil.which("node")
    if not node:
        return None
    r = subprocess.run(
        [node, "--experimental-vm-modules", "--no-warnings", "-e", PARSE_ALL],
        input=json.dumps({"scripts": scripts, "module": module}),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if r.returncode:
        raise AssertionError("node could not read the scripts:\n%s" % r.stderr)
    return json.loads(r.stdout)


def module_errors(directory: Path = VIEWER) -> list[str] | None:
    """Every module under js/ through the build's first step and node's parser: its types taken out
    (tools/strip_types.mjs refuses a module TypeScript cannot parse with a SyntaxError), then its code parsed as an ES
    module. 'js/name.ts: <error>' for each that fails ([] = all parse), None without node."""
    names = viewer_modules(directory)
    if not shutil.which("node"):
        return None
    results = strip_results(tuple((n, (directory / n).read_text(encoding="utf-8")) for n in names))
    out = ["%s: %s" % (n, text) for n, (ok, text) in zip(names, results, strict=True) if not ok]
    stripped = [(n, text) for n, (ok, text) in zip(names, results, strict=True) if ok]
    errors = script_errors([text for _, text in stripped], module=True) or []
    return out + ["%s: %s" % (stripped[int(e.split(":")[0].split()[1])][0], e) for e in errors]


class ViewerFiles(unittest.TestCase):
    """The packaged viewer files, their stylesheets, and how the server puts them back together."""

    def test_stylesheet_list_covers_every_css_part_once(self):
        """An omitted stylesheet would disappear from the page."""
        self.assertEqual(assemble.VIEWER_DIR, VIEWER)
        listed = assemble.STYLESHEETS
        on_disk = [p.relative_to(VIEWER).as_posix() for p in (VIEWER / "css").rglob("*") if p.is_file()]
        self.assertCountEqual(listed, on_disk)
        for name in listed:
            self.assertTrue((VIEWER / name).read_bytes().endswith(b"\n"), name)

    def test_source_modules_end_with_a_newline(self):
        """Source inspections read whole lines from each module."""
        for name in viewer_modules():
            self.assertTrue((VIEWER / name).read_bytes().endswith(b"\n"), name)

    def test_assembled_page_is_the_parts_joined_in_cascade_order(self):
        """load_viewer_html() is index.html with the stylesheet marker replaced by its parts joined in the listed order
        without their comments - nothing added between or around them, every rule as written - load_viewer_script() is the built script as the repository keeps it, and
        neither the served template nor the served script keeps a marker."""
        page = (VIEWER / "index.html").read_text(encoding="utf-8")
        css = viewer_css()
        served = assemble.load_viewer_html(VIEWER)
        self.assertEqual(served, page.replace("__APP_CSS__", assemble.without_css_comments(css)))
        # Against a plain reading of the sources, not the build's own: the same rules, blank space aside.
        before, after = page.split("__APP_CSS__")
        rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertEqual("".join(served[len(before) : -len(after)].split()), "".join(rules.split()))
        self.assertEqual(
            assemble.load_viewer_script(VIEWER), (VIEWER / "dist" / "viewer.js").read_text(encoding="utf-8")
        )
        self.assertNotIn("__APP_", HTML)

    def test_inline_css_preserves_cascade_order_and_file_contents(self):
        """Conflicting rules in the fixture reach the browser in the declared cascade order."""
        with tempfile.TemporaryDirectory() as d, patch.object(assemble, "STYLESHEETS", ("css/z.css", "css/a.css")):
            root = Path(d)
            (root / "css").mkdir()
            (root / "css/z.css").write_text("b{color:red}\n", encoding="utf-8")
            (root / "css/a.css").write_text("b{color:blue}\n", encoding="utf-8")
            (root / "index.html").write_text("<style>__APP_CSS__</style>", encoding="utf-8")
            self.assertEqual(assemble.load_viewer_html(root), "<style>b{color:red}\nb{color:blue}\n</style>")


class ViewerScriptParses(unittest.TestCase):
    """The served page's inline scripts and its script are valid JavaScript to node's parser, whatever the part files look
    like alone."""

    def setUp(self):
        """Skip without node, unless LIMN_TEST_REQUIRE_NODE=1 (CI), where a missing node is a failure."""
        if shutil.which("node"):
            return
        if os.environ.get("LIMN_TEST_REQUIRE_NODE") == "1":
            self.fail("node is required (LIMN_TEST_REQUIRE_NODE=1) but not installed")
        self.skipTest("node is not installed")

    def test_every_script_of_the_served_page_parses(self):
        """The page GET / serves has two inline scripts (in the head: theme and language), and the script it loads (GET
        /viewer.js: the built script, every placeholder filled) is the viewer's; node parses each as a classic script."""
        page = page_for("Paper", "#2563eb")
        scripts = inline_scripts(page)
        self.assertEqual(len(scripts), 2)
        built = (VIEWER / "dist" / "viewer.js").read_text(encoding="utf-8")
        unfilled = re.split(r"__[A-Z_]+__", built)[0]  # the built script up to its first placeholder
        self.assertTrue(SCRIPT.startswith(unfilled))
        self.assertEqual(script_errors([*scripts, SCRIPT]), [])

    def test_every_module_parses_and_a_planted_error_names_its_module(self):
        """Each source module parses as an ES module; one bad line at the top of a module in the middle of the list is a
        SyntaxError reported for that module, while the same folder without the plant parses (so the failure is the
        plant, not the copy)."""
        with tempfile.TemporaryDirectory() as d:
            copy = Path(d) / "viewer"
            shutil.copytree(VIEWER, copy)
            self.assertEqual(module_errors(copy), [])
            names = viewer_modules(copy)
            victim = names[len(names) // 2]
            (copy / victim).write_text("const = 1;\n" + (copy / victim).read_text(encoding="utf-8"), encoding="utf-8")
            errors = module_errors(copy)
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("SyntaxError", errors[0])
            self.assertTrue(errors[0].startswith(victim + ": "), errors[0])

    def test_the_served_service_worker_parses(self):
        """GET /sw.js serves viewer/sw.js as it is (SW_JS), and node parses it as a classic script."""
        self.assertEqual(SW_JS, (VIEWER / "sw.js").read_text(encoding="utf-8"))
        r = subprocess.run(
            [shutil.which("node"), "--check", str(VIEWER / "sw.js")],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)


class ViewerScriptRoute(Base):
    """GET /viewer.js serves the page's script: JavaScript, revalidated, host-checked, the very text the page's key names."""

    def get(self, path, headers=None):
        code, h, raw = split_resp(self.talk(req("GET", path, headers=headers)))
        return code, h, raw

    def test_the_script_route_serves_the_script_the_page_names(self):
        """The page loads /viewer.js?v=<key> once; that URL answers the filled script whose key it is, as JavaScript that
        the browser asks again on every load (as it did when the script came inside the page), with a policy that only
        forbids framing. Another host is refused as for any GET."""
        page = page_for("Paper", "#2563eb")
        key = assemble.script_key(VIEWER_FILES.script)
        self.assertEqual(page.count('<script src="/viewer.js?v=%s"></script>' % key), 1)
        code, h, raw = self.get("/viewer.js?v=" + key)
        self.assertEqual(code, 200)
        self.assertEqual(h["content-type"], "text/javascript; charset=utf-8")
        self.assertEqual(h["cache-control"], "no-cache")
        self.assertEqual(h["content-security-policy"], "frame-ancestors 'none'")
        self.assertEqual(raw.decode("utf-8"), VIEWER_FILES.script)
        self.assertEqual(self.get("/viewer.js", {"Host": "evil.example"})[0], 403)

    def test_a_page_of_another_version_gets_a_script_that_opens_it_again(self):
        """A page that came from the version before asks for that version's script after the restart. This version's
        script does not fit that page, so the answer is a small one that loads the page again. It is a 200, since a
        browser runs no other, and no cache or service worker may keep it: under that address belongs the old script.
        A client that names no version gets the script."""
        code, h, raw = self.get("/viewer.js?v=0123456789abcdef", {"If-None-Match": "*", "Accept-Encoding": "gzip"})
        self.assertEqual(code, 200)
        self.assertEqual(h["content-type"], "text/javascript; charset=utf-8")
        self.assertEqual((h["cache-control"], h["vary"], h.get("etag")), ("no-store", "*", None))
        self.assertEqual(raw.decode("utf-8"), PAGE_AGAIN)
        self.assertEqual(self.get("/viewer.js")[2].decode("utf-8"), VIEWER_FILES.script)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_page_is_opened_again_once_and_then_told(self):
        """Loaded again within the minute, or with a session storage the browser refuses, the page says in the page's
        language what to do instead of loading for ever. A minute later it may load again by itself."""
        js = (
            """
            const kept = {}, out = [];
            let now = 1e12, refused = false;
            Date.now = () => now;
            const sessionStorage = {
              getItem: k => { if (refused) throw new Error('refused'); return kept[k] ?? null; },
              setItem: (k, v) => { kept[k] = v; },
            };
            const location = {reload: () => out.push('reload')};
            const window = {LIMN_LANG: 'ko'};
            const document = {
              createElement: () => ({setAttribute() {}, style: {}}),
              body: {appendChild: p => out.push(p.textContent)},
            };
            const run = () => { %s };
            run(); now += 5000; run(); window.LIMN_LANG = 'en'; run(); now += 60000; run(); now -= 9e6; run();
            refused = true; run();
            console.log(JSON.stringify(out));
            """
            % PAGE_AGAIN
        )
        ko = "페이지를 여는 사이에 Limn이 업데이트됐습니다. 페이지를 새로 고치세요."
        en = "Limn was updated while this page was loading. Reload the page."
        self.assertEqual(json.loads(run_node(js)), ["reload", ko, en, "reload", "reload", en])


class ViewerTransfer(Base):
    """How the viewer's own files travel: gzip for a browser that asks, and no second download of a file it still holds.

    A phone on a slow network waits for these files before the first page shows, so their size on the wire is what the
    first visit costs. The bytes a client reads are the same either way."""

    TEXT = (
        "/",
        "/viewer.js",
        "/md-parse.mjs",
        "/sw.js",
        "/vendor/pdfjs/pdf.min.mjs",
        "/vendor/pdfjs/pdf.worker.min.mjs",
        "/vendor/markdown-it/markdown-it.esm.min.mjs",
        "/vendor/mermaid/worker.mjs",
        "/vendor/katex/katex.mjs",
        "/vendor/katex/katex.css",
        "/vendor/pretendard/pretendard.css",
    )

    def get(self, path, headers=None):
        """One GET on its own connection: status, lowercase headers, body."""
        return split_resp(self.talk(req("GET", path, headers=headers)))

    def test_a_text_file_goes_out_compressed_when_asked(self):
        """Every text file of the viewer: gzip and its own length for a client that takes it, the plain bytes for one
        that does not, the same content in both, and Vary so that no cache between them mixes the two up."""
        for path in self.TEXT:
            with self.subTest(path):
                code, plain_head, plain = self.get(path)
                self.assertEqual((code, plain_head.get("content-encoding")), (200, None))
                self.assertEqual(plain_head["vary"], "Accept-Encoding")
                code, head, packed = self.get(path, {"Accept-Encoding": "gzip, deflate, br"})
                self.assertEqual((code, head.get("content-encoding")), (200, "gzip"))
                self.assertEqual(head["vary"], "Accept-Encoding")
                self.assertEqual(head["content-length"], str(len(packed)))
                self.assertEqual(gzip.decompress(packed), plain)
                self.assertLess(len(packed), len(plain) / 2)
                for name in ("content-type", "cache-control", "content-security-policy"):
                    self.assertEqual(head[name], plain_head[name], name)

    def test_a_refused_coding_gets_plain_bytes(self):
        """gzip;q=0 is a refusal."""
        code, head, body = self.get("/viewer.js", {"Accept-Encoding": "gzip;q=0, *"})
        self.assertEqual((code, head.get("content-encoding")), (200, None))
        self.assertEqual(body.decode("utf-8"), VIEWER_FILES.script)

    def test_pictures_fonts_answers_and_refusals_stay_as_they_are(self):
        """A picture or a font is packed already. An API answer holds people's text beside what a request sent, so it
        is never compressed; nor is a refusal."""
        font = next((assemble.default_pretendard_dir()).glob("*.woff2")).name
        for path, want in (
            ("/favicon-32.png", 200),
            ("/vendor/pretendard/" + font, 200),
            ("/api/version", 200),
            ("/api/pins", 200),
            ("/api/docs", 200),
            ("/vendor/pdfjs/none.mjs", 404),
        ):
            with self.subTest(path):
                code, head, _ = self.get(path, {"Accept-Encoding": "gzip"})
                self.assertEqual(code, want)
                self.assertNotIn("content-encoding", head)
                self.assertNotIn("vary", head)

    def test_a_script_the_browser_still_holds_is_not_sent_again(self):
        """The scripts are asked for again on every load (no-cache), so without a validator each visit downloads them
        whole. A client that names the tag it holds, from either form, gets an empty 304 with the tag, the cache rule
        and Vary; another tag gets the file."""
        for path in self.TEXT[1:]:
            with self.subTest(path):
                tags = {self.get(path, {"Accept-Encoding": e})[1].get("etag") for e in ("gzip", "identity")}
                self.assertEqual(len(tags), 1)
                tag = tags.pop()
                self.assertRegex(tag or "", r'^W/"[0-9a-f]{16}"$')
                code, head, body = self.get(path, {"Accept-Encoding": "gzip", "If-None-Match": tag})
                self.assertEqual((code, body), (304, b""))
                self.assertEqual((head["etag"], head["vary"]), (tag, "Accept-Encoding"))
                self.assertEqual(head["cache-control"], self.get(path)[1]["cache-control"])
                self.assertEqual(self.get(path, {"If-None-Match": 'W/"0000000000000000"'})[0], 200)

    def test_the_page_itself_has_no_tag(self):
        """The page is no-store, so no browser holds one to ask about, and nothing answers 304 for it."""
        head = self.get("/")[1]
        self.assertEqual((head.get("etag"), head["cache-control"]), (None, "no-store"))
        self.assertEqual(self.get("/", {"If-None-Match": "*"})[0], 200)

    def test_two_files_never_share_a_tag(self):
        """The tag is made of the content, so another file or another edition of one is another tag."""
        tags = [self.get(path)[1].get("etag") for path in self.TEXT[1:]]
        self.assertEqual(len(set(tags)), len(tags))


class ServiceWorkerRoute(Base):
    """GET /sw.js serves the notification service worker: JavaScript, not cached, host-checked, no app-data cache."""

    def setUp(self):
        super().setUp()

    def get(self, path, headers=None):
        code, h, raw = split_resp(self.talk(req("GET", path, headers=headers)))
        return code, h, raw

    def test_service_worker_route(self):
        code, h, raw = self.get("/sw.js")
        self.assertEqual(code, 200)
        self.assertEqual(h["content-type"], "text/javascript; charset=utf-8")
        self.assertEqual(h["cache-control"], "no-cache")
        js = raw.decode()
        self.assertIn("notificationclick", js)
        self.assertIn("clients.openWindow", js)
        # v0.2.2: [되살리기] on a 'dropped' notification
        self.assertIn(sq("postMessage({type:e.action==='restore'?'restore-pin':'open-pin'"), sq(js))
        self.assertIn("addEventListener('fetch'", js)  # keeps the document for reading with no network
        self.assertIn("startsWith('/api/')", js)  # but never a pin or meta answer: a stale list is not the current one
        code, _, _ = self.get("/sw.js", {"Host": "evil.example"})
        self.assertEqual(code, 403)
        if shutil.which("node"):
            r = subprocess.run(["node", "--check", "-"], input=js, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
