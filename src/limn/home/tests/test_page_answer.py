"""The home page's files: how page_answer.py fills and answers them, and what the files themselves must hold - an
English sentence for every Korean one and none to spare, no colour outside the tokens, icons and wordmark as they are
drawn elsewhere in Limn.

Run: uv run pytest -q src/limn/home/tests/test_page_answer.py
"""

import json
import re
import shutil
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from limn.home import page_answer
from limn.home.page_answer import PAGE_DIR, home_page_answer, read_home_page
from limn.home.refusal_answer import PAGES, STATUS
from limn.viewer import assemble
from limn.web.csp import page_policy

from helpers_home import FONT_VERSION, home_page

HANGUL = re.compile("[가-힣]")
PAGE = (PAGE_DIR / "index.html").read_text(encoding="utf-8")
SCRIPT = (PAGE_DIR / "home.js").read_text(encoding="utf-8")
STYLE = (PAGE_DIR / "home.css").read_text(encoding="utf-8")
WORDS = json.loads((PAGE_DIR / "home_en.json").read_text(encoding="utf-8"))


class PageWords(HTMLParser):
    """Collects the page's Korean text and labels, without what translate=no keeps as it is."""

    VOID = frozenset({"input", "img", "meta", "link", "br"})

    def __init__(self) -> None:
        super().__init__()
        self.found: set[str] = set()
        self.kept: list[bool] = []

    def handle_starttag(self, tag, attrs):
        """Keep the labels, and whether the element's text is to be left alone."""
        given = dict(attrs)
        if tag not in self.VOID:
            self.kept.append(given.get("translate") == "no" or tag == "script")
        for name in ("aria-label", "placeholder", "title"):
            if HANGUL.search(given.get(name) or ""):
                self.found.add(given[name])

    def handle_startendtag(self, tag, attrs):
        """An element that closes itself holds no text."""

    def handle_endtag(self, tag):
        """Leave the element."""
        self.kept.pop()

    def handle_data(self, data):
        """Keep a Korean text."""
        if HANGUL.search(data) and not any(self.kept):
            self.found.add(data.strip())


def script_literals(script: str) -> list[tuple[str, str]]:
    """Each string literal of the script with Korean in it, and the code before it. Comments are left out."""
    code = re.sub(r"^\s*(//|/?\*).*$|/\*\*.*?\*/|\s// .*$", "", script, flags=re.M)
    return [
        (code[max(0, m.start() - 80) : m.start()], m[2])
        for m in re.finditer(r"(['\"`])((?:\\.|(?!\1)[^\\\n])*)\1", code)
        if HANGUL.search(m[2])
    ]


class Words(unittest.TestCase):
    """Korean is the source, and home_en.json holds the English of every sentence of it."""

    def test_every_korean_sentence_has_english_and_none_is_unused(self):
        words = PageWords()
        words.feed(PAGE)
        answered = {text for texts in PAGES.values() for text in texts} | {"논문 목록", "열 수 없습니다 ({code})"}
        used = words.found | {text for _, text in script_literals(SCRIPT)} | answered
        self.assertGreater(len(used), 80)
        self.assertEqual(used - WORDS.keys(), set(), "no English for these")
        self.assertEqual({key for key in WORDS if not key.startswith("reason:")} - used, set(), "nothing says these")

    def test_the_script_says_korean_only_through_say(self):
        bare = [text for before, text in script_literals(SCRIPT) if not re.search(r"\bsay\(\s*$", before)]
        self.assertEqual(bare, [])

    def test_every_reason_the_home_gives_has_english_and_a_line_in_the_handbook(self):
        """The reason unexpected is left out: only a command reads it, never the page."""
        code = "\n".join(path.read_text(encoding="utf-8") for path in PAGE_DIR.parent.glob("*.py"))
        given = re.findall(r'(?:ReasonCode\(|reason=|"reason": |InputRejected\(\w+, )"([a-z_]+)"', code)
        reasons = (set(given) | set(STATUS) | set(PAGES)) - {"unexpected"}
        self.assertGreater(len(reasons), 25)
        self.assertEqual({reason for reason in reasons if "reason:" + reason not in WORDS}, set())
        handbook = (Path(__file__).resolve().parents[4] / "docs/handbook/home.md").read_text(encoding="utf-8")
        table = handbook.split("\n## HTTP\n", 1)[1].split("\n## ", 1)[0]
        self.assertEqual({key for key in WORDS if key.startswith("reason:") and "`%s`" % key[7:] not in table}, set())

    def test_the_english_is_english_and_keeps_every_place(self):
        for key, entry in WORDS.items():
            for text in entry.values() if isinstance(entry, dict) else (entry,):
                self.assertNotRegex(text, HANGUL)
                self.assertTrue(text)
                if not key.startswith("reason:"):
                    self.assertEqual(set(re.findall(r"\{\w+\}", text)), set(re.findall(r"\{\w+\}", key)), key)


class Answers(unittest.TestCase):
    """What read_home_page fills and home_page_answer gives back."""

    def test_each_file_is_answered_with_its_type_and_a_tag(self):
        page = home_page()
        kinds = {
            "/": "text/html",
            "/home.css": "text/css",
            "/home.js": "text/javascript",
            "/sw.js": "text/javascript",
            "/home_en.json": "application/json",
        }
        for path, kind in kinds.items():
            reply = home_page_answer(page, path)
            self.assertTrue(reply.ctype.startswith(kind + "; charset=utf-8"), reply.ctype)
            self.assertRegex(reply.etag, r'^W/"[0-9a-f]{16}"$')
            self.assertEqual((reply.code, reply.cache, reply.compress), (200, "no-cache", True))
            self.assertEqual(reply.csp is not None, path == "/")
        for other in ("/index.html", "/home", "", "/home.js/", "/../home_en.json"):
            self.assertIsNone(home_page_answer(page, other))

    def test_the_page_is_filled_for_the_run(self):
        for lang, default in (("en", "'en'"), ("ko", "'ko'"), (None, "''")):
            page = read_home_page("/* tokens */", lang, font_version=FONT_VERSION)
            html = page.answers["/"].body.decode()
            self.assertIn("lang=" + default, html)
            self.assertNotRegex(html, r"__[A-Z_]+__")
            self.assertIn("pretendard.css?v=" + FONT_VERSION, html)
            for path in ("/home.css", "/home.js"):
                self.assertIn("%s?v=%s" % (path, page.answers[path].etag[3:-1]), html)

    def test_the_tokens_come_first_and_their_accent_is_filled(self):
        css = home_page().answers["/home.css"].body.decode()
        self.assertLess(css.index("--background:"), css.index(".bar {"))
        self.assertNotIn("__ACCENT__", css)
        self.assertIn("--brand:var(--primary)", css)

    def test_a_change_changes_the_tag_and_the_address(self):
        one, other = (read_home_page(tokens, None, font_version=FONT_VERSION) for tokens in ("a{}", "b{}"))
        for path in ("/", "/home.css"):
            self.assertNotEqual(one.answers[path].etag, other.answers[path].etag)
        self.assertEqual(one.answers["/home.js"].etag, other.answers["/home.js"].etag)

    def test_the_policy_names_the_inline_scripts_and_no_other_way_in(self):
        reply = home_page().answers["/"]
        self.assertEqual(reply.csp, page_policy(reply.body.decode()))
        self.assertEqual(len(re.findall("'sha256-", reply.csp)), 2)
        self.assertNotIn("unsafe", reply.csp)
        self.assertNotRegex(PAGE, r"\son[a-z]+=|\sstyle=|javascript:")

    def test_a_page_that_lost_a_place_is_refused(self):
        with tempfile.TemporaryDirectory() as made:
            folder = Path(made) / "page"
            shutil.copytree(PAGE_DIR, folder)
            (folder / "index.html").write_text(PAGE.replace("__HOME_JS_KEY__", "1"), encoding="utf-8")
            with mock.patch.object(page_answer, "PAGE_DIR", folder), self.assertRaises(ValueError):
                read_home_page("", None, font_version=FONT_VERSION)


class Drawing(unittest.TestCase):
    """What the page is drawn with is Limn's own: the tokens' colours, Lucide's icons, the brand's wordmark."""

    def test_colours_are_written_only_in_the_tokens(self):
        rules = re.sub(r"/\*.*?\*/", "", STYLE, flags=re.S)
        self.assertEqual(re.findall(r":[^;{]*#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl|oklch)a?\(", rules), [])
        named = set(re.findall(r"var\((--[\w-]+)", rules))
        known = set(re.findall(r"(--[\w-]+)\s*:", home_page().answers["/home.css"].body.decode()))
        self.assertEqual(named - known, set())

    def test_the_icons_are_the_viewers_and_each_is_used(self):
        drawn = dict(re.findall(r'<symbol id="i-([a-z-]+)" viewBox="0 0 24 24">(.*?)</symbol>', PAGE))
        for name in drawn.keys() & assemble.LUCIDE.keys():
            self.assertEqual(drawn[name], assemble.LUCIDE[name], name)
        # Lucide's own, which no screen of the viewer draws (vendor/lucide/README.md)
        self.assertEqual(drawn.keys() - assemble.LUCIDE.keys(), {"ellipsis", "folder", "git-branch", "lock", "users"})
        used = set(re.findall(r'href="#i-([a-z-]+)"', PAGE)) | set(re.findall(r"'([a-z-]+)'", SCRIPT))
        self.assertEqual(drawn.keys() - used, set())
        self.assertEqual(set(re.findall(r'href="#i-([a-z-]+)"', PAGE)) - drawn.keys(), set())

    def test_the_wordmark_is_the_brands(self):
        brand = (assemble.BRAND_DIR / "limn-wordmark-light-20.svg").read_text(encoding="utf-8")
        mark = PAGE[PAGE.index('<svg class="wordmark"') :]
        self.assertEqual(re.findall(r' d="([^"]+)"', mark[: mark.index("</svg>")]), re.findall(r' d="([^"]+)"', brand))

    def test_the_font_version_is_the_bundled_one(self):
        self.assertEqual(FONT_VERSION, assemble.PRETENDARD_VERSION)
