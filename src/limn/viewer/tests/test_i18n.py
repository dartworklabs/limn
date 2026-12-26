"""Viewer UI language: the English message table (src/limn/viewer/ui_en.json) and its wiring.

The Korean strings in the HTML template are the source. In English mode the viewer swaps every string
found in the table, and composed strings go through translateTemplate() with a parameterised key ('{n}쪽'). The agent
contract (pins.md, API) is not translated.
"""

import ast
import importlib.util
import json
import re
import shutil
import socket
import tempfile
import threading
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from limn.administration import member_state, serve_documents as startup_documents
from limn.administration.targets import cli_audit
from limn.builds import answer as build_answer
from limn.pins.claims import input as claims_input
from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.location import http as location_http
from limn.pins.location.resolve import SourceNotNamed
from limn.revisions import answer as revision_answer, execution
from limn.revisions.scope import ScopeUnreadable
from limn.runtime import config
from limn.security.access import LOCAL_ACTOR
from limn.viewer import assemble
from limn.web.errors import HTTPError, error_page_html

import helpers_js
from helpers import (
    HTML,
    SCRIPT_SQ,
    UI_EN,
    ApplicationFixture,
    add_pin,
    blank_png,
    edit_stored,
    extract_js_fn,
    fresh_runtime,
    js_const,
    js_i18n,
    page_for,
    run_config,
    run_node,
    script_page_for,
    serve_viewer,
    shut_wr,
    sq,
)
from helpers_access import ALICE_ACTOR
from helpers_authority import post_authority
from helpers_browser import ChromiumTestCase, booted, settle, watch_idle

if TYPE_CHECKING:
    from playwright.sync_api import Page

ROOT = Path(__file__).resolve().parents[4]
PKG = ROOT / "src" / "limn"
spec = importlib.util.spec_from_file_location("limn_server_i18n", PKG / "server.py")
ps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ps)

HANGUL = re.compile(r"[가-힣]")
UI_ATTRS = ("data-tip", "aria-label", "title", "placeholder")


def static_ui_strings(html):
    """Korean text nodes and UI attributes of the static markup (body up to the first <script>). Text inside a
    translate="no" element is not UI to translate (the language segment's own names, a label) and is left out."""
    body = html[html.index("<body") : html.index("<script", html.index("<body"))]
    found = set()
    void = {"input", "br", "wbr", "img", "meta", "link", "hr", "source"}

    class P(HTMLParser):
        """Collect visible Korean text and UI attributes outside SVG and style blocks and translate="no" text."""

        skip = 0
        fixed: list[bool] = []

        def handle_starttag(self, tag, attrs):
            if tag in ("svg", "style"):
                self.skip += 1
            if tag not in void:
                self.fixed.append(dict(attrs).get("translate") == "no")
            for k, v in attrs:
                if k in UI_ATTRS and v and HANGUL.search(v):
                    found.add(v.strip())

        def handle_endtag(self, tag):
            if tag in ("svg", "style") and self.skip:
                self.skip -= 1
            if tag not in void and self.fixed:
                self.fixed.pop()

        def handle_data(self, d):
            d = d.strip()
            if not self.skip and not any(self.fixed) and d and HANGUL.search(d) and not d.startswith("__"):
                found.add(d)

    P().feed(body)
    return found


LIT = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"")
# A `name: 'text'` entry of a JS object literal. As in LIT, only the `\\.` branch takes a backslash, so each
# character has one way to match and an unterminated quote fails at once instead of backtracking over the rest.
ENTRY = re.compile(r"\w+:\s*(['\"])((?:\\.|(?!\1)[^\\])*)\1")


def first_arg(src, i):
    """src[i] is '(' - the text of the first call argument (up to the top-level ',' or ')')."""
    depth, j, q = 0, i, None
    while j < len(src):
        c = src[j]
        if q:
            if c == "\\":
                j += 2
                continue
            if c == q:
                q = None
        elif c in "'\"":
            q = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return src[i + 1 : j]
        elif c == "," and depth == 1:
            return src[i + 1 : j]
        j += 1
    return ""


def composed_keys(html):
    """Korean string literals passed (directly or through a ?: choice) as the key of translateTemplate() or translate() in the viewer script."""
    keys = set()
    for m in re.finditer(r"(?<![\w.$])(?:translate|translateTemplate)\(", html):
        for lm in LIT.finditer(first_arg(html, m.end() - 1)):
            k = lm.group(1) if lm.group(1) is not None else lm.group(2)
            k = k.replace("\\'", "'").replace("\\\\", "\\")
            if HANGUL.search(k):
                keys.add(k.strip())
    return keys


class MessageTable(unittest.TestCase):
    """Translation entries cover composed and static messages with valid placeholders."""

    def test_table_loads_and_values_are_english(self):
        """Keys are Korean UI strings, or reason:<code> for an API error reason (src/limn/web/tests/test_errors.py); values are English."""
        self.assertGreater(len(UI_EN), 300)
        for k, v in UI_EN.items():
            self.assertTrue(HANGUL.search(k) or re.fullmatch(r"reason:[a-z][a-z0-9_]*", k), k)
            for form in v.values() if isinstance(v, dict) else [v]:
                self.assertFalse(HANGUL.search(form), (k, v))
                self.assertTrue(form.strip(), k)

    def test_templates_keep_their_placeholders(self):
        # A composed key ('{n}쪽') and its English value use the same {name} slots; the English side may drop
        # a Korean-only slot (the particle {p}). Plural forms are {"one", "other"}, chosen by the n the caller passes.
        slots = re.compile(r"\{(\w+)\}")
        for k, v in UI_EN.items():
            forms = list(v.values()) if isinstance(v, dict) else [v]
            if isinstance(v, dict):
                self.assertEqual(set(v) - {"one", "other"}, set(), k)
                self.assertIn("other", v, k)
            for form in forms:
                self.assertLessEqual(set(slots.findall(form)), set(slots.findall(k)), (k, form))
                if set(slots.findall(k)) - {"p"}:
                    self.assertTrue(set(slots.findall(form)), (k, form))

    def test_plural_values_are_rejected_when_malformed(self):
        path = PKG / "viewer/ui_en.json"
        good = assemble.load_ui_messages(path)
        self.assertEqual(good["{n}줄"], {"one": "{n} line", "other": "{n} lines"})
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ui_en.json").write_text(
                json.dumps({"가": "A", "{n}나": {"one": "x"}, "{n}다": {"other": "y", "few": "z"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(assemble.load_ui_messages(Path(d) / "ui_en.json"), {"가": "A"})
        self.assertTrue(path.exists())

    def test_every_composed_key_has_a_translation(self):
        used = composed_keys(HTML)
        self.assertGreater(len(used), 150)
        self.assertEqual(sorted(k for k in used if k not in UI_EN), [])

    def test_every_named_request_has_a_translation(self):
        """A failed request is said by the name its caller gives it (what: '핀 읽기'), which api() translates where
        composed_keys() cannot see it: every such name has an English entry."""
        names = {m.group(2) for m in re.finditer(r"\bwhat:\s*(['\"])((?:\\.|(?!\1)[^\\])*)\1", HTML)}
        self.assertGreater(len(names), 20)
        self.assertEqual(sorted(n for n in names if HANGUL.search(n) and n not in UI_EN), [])

    def test_every_tooltip_text_has_a_translation(self):
        """The tooltip table TIP_TEXT (platform/i18n.ts) reaches the screen through translate(TIP_TEXT.x), which composed_keys() cannot see: every text
        in it has an English entry, so a new tooltip is never left in Korean."""
        table = js_const("TIP_TEXT")
        texts = [re.sub(r"\\(.)", r"\1", m.group(2)) for m in ENTRY.finditer(table)]
        self.assertGreater(len(texts), 20)
        self.assertEqual(sorted(t for t in texts if t not in UI_EN), [])

    def test_a_table_entry_keeps_its_escapes_and_an_unclosed_entry_yields_nothing(self):
        """ENTRY reads an escaped quote as text and the other quote style as it is. An entry whose quote never closes
        (e, where the final quote is escaped) yields nothing: the test above then misses a tooltip, which is a
        failure, rather than reading the escaped quote as the end of the text."""
        body = "a:'plain', b:'it\\'s', c:\"a 'quoted' word\", d:'', e:'a\\'"
        self.assertEqual([m.group(2) for m in ENTRY.finditer(body)], ["plain", "it\\'s", "a 'quoted' word", ""])

    def test_every_static_ui_string_has_a_translation(self):
        html = page_for("A-DEMO", "#2563eb")

        def covered(s):  # same lookup as translateMessage(): the whole string, else each part around ' — ' or ' · '
            if s in UI_EN:
                return True
            for sep in (" — ", " · "):
                if s.find(sep) > 0:
                    return all(p in UI_EN or not HANGUL.search(p) for p in s.split(sep))
            return False

        missing = sorted(s for s in static_ui_strings(html) if not covered(s))
        self.assertEqual(missing, [])

    def test_chrome_strings_are_covered(self):
        """The main chrome's Korean strings each have an English entry - the help title's text after the wordmark
        ("— 사용법") among them, so the English help header never shows Hangul."""
        for s in (
            "PDF 재빌드",
            "도움말",
            "메뉴",
            "도구 및 설정",
            "메뉴로 돌아가기",
            "선택",
            "닫힌 핀",
            "— 사용법",
            "화면 언어를 바꿉니다 (한국어 / English)",
        ):
            self.assertIn(s, UI_EN)


class Wiring(unittest.TestCase):
    """The assembled viewer embeds safe translations and chooses a language consistently."""

    def test_table_is_embedded_and_script_safe(self):
        """The message table is in the script the page loads, filled, and written so that no string closes a script."""
        html = script_page_for("A-DEMO", "#2563eb")
        self.assertNotIn("__UI_EN_JSON__", html)
        # build_html fills placeholders; keys must not contain them
        self.assertFalse([k for k in UI_EN if "__" in k])
        m = re.search(r"I18N_EN\s*=\s*(\{.*?\}),\s*I18N_ATTRS\s*=", html, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(json.loads(m.group(1).replace("<\\/", "</")), UI_EN)
        self.assertNotIn("</script", m.group(1))

    def test_language_choice_order(self):
        """The head script's order (docs/handbook/viewer.md §뷰어 규칙을 바꿀 때): the saved choice (a ?lang= link writes it
        first), then the instance's --ui-lang (__UI_LANG__, filled per run), then the browser's language."""
        head = HTML[: HTML.index("<body")]
        i_q, i_saved, i_default, i_nav = (
            head.index(x) for x in ("get('lang')", "getItem('limnLang')", "'__UI_LANG__'", "navigator.language")
        )
        self.assertLess(i_q, i_saved)
        self.assertLess(i_saved, i_default)
        self.assertLess(i_default, i_nav)
        self.assertIn("indexOf('ko')===0?'ko':'en'", head)

    def test_messages_boot_and_switch_are_wired(self):
        """A status-line message and a banner translate their text when made, unless the caller already did and it
        quotes what people wrote (options.literal: notifyShow, another document's name); boot starts the translator first; the
        language segment says which language it switches to."""
        for fn in ("lineNote", "bannerNote"):
            self.assertIn(
                sq("msg:options.literal?String(message):translateMessage(message)"), sq(extract_js_fn(fn)), fn
            )
        self.assertIn(sq("async function boot(){i18nStart();"), SCRIPT_SQ)
        self.assertIn('id="m-lang"', HTML)
        self.assertIn(
            sq("case 'lang':switchLang(control.dataset.lang);break;"), SCRIPT_SQ
        )  # the segment says which language


class BrowserLanguage(ChromiumTestCase):
    """Real Chromium: ?lang=en switches the chrome to English, ko keeps Korean."""

    @classmethod
    def setUpClass(cls):
        """Start Chromium and build the viewer page (boot() off) once for the class."""
        super().setUpClass()
        cls.html = script_page_for("A-DEMO", "#2563eb").replace("\nboot();", "\n")

    def open(self, query, locale, html=None, saved=None):
        """The page (html, else the class's) at http://viewer.test/<query> in a browser of locale, with limnLang saved
        first when saved is given; its i18nStart() has run."""
        context = self.browser.new_context(locale=locale)
        self.addCleanup(context.close)
        if saved:
            context.add_init_script("try{localStorage.setItem('limnLang',%s)}catch(e){}" % json.dumps(saved))
        page = context.new_page()
        body = html or self.html
        page.route(
            "**/*",
            lambda route: (
                route.fulfill(content_type="text/html", body=body)
                if route.request.url.startswith("http://viewer.test/")
                else route.abort()
            ),
        )
        page.goto("http://viewer.test/" + query)
        page.evaluate("i18nStart()")
        return page

    def test_query_parameter_english(self):
        """?lang=en wins over a Korean browser: the chrome, the language segment and a status-line message are English."""
        page = self.open("?lang=en", "ko-KR")
        self.assertEqual(page.evaluate("document.documentElement.lang"), "en")
        self.assertEqual(page.text_content("#btn-rebuild .lbl").strip(), UI_EN["PDF 재빌드"])
        self.assertEqual(page.get_attribute("#btn-settings", "aria-label"), UI_EN["설정"])
        # the language segment checks the current language (it showed the other one's name, UX audit P4.4)
        self.assertEqual(page.text_content("#m-lang [aria-checked=true]").strip(), "English")
        page.evaluate("lineNote('저장을 되돌렸습니다',NOTICE_KIND.OK)")
        self.assertIn("Reverted the save", page.text_content("#status"))

    def test_browser_language_decides_without_a_choice(self):
        page = self.open("", "en-US")
        self.assertEqual(page.evaluate("LANG"), "en")
        page = self.open("", "ko-KR")
        self.assertEqual(page.evaluate("LANG"), "ko")
        self.assertEqual(page.text_content("#btn-rebuild .lbl").strip(), "PDF 재빌드")
        self.assertEqual(page.text_content("#m-lang [aria-checked=true]").strip(), "한국어")

    def test_saved_choice_wins_over_browser_language(self):
        page = self.open("?lang=ko", "en-US")
        self.assertEqual(page.evaluate("LANG"), "ko")
        page2 = page.context.new_page()
        page2.route(
            "**/*",
            lambda route: (
                route.fulfill(content_type="text/html", body=self.html)
                if route.request.url.startswith("http://viewer.test/")
                else route.abort()
            ),
        )
        page2.goto("http://viewer.test/")
        self.assertEqual(page2.evaluate("LANG"), "ko")

    def test_the_instance_default_beats_the_browser_and_loses_to_the_saved_choice(self):
        """--ui-lang en on a Korean phone with nothing saved: English. The same with Korean saved on the device: Korean.
        Without --ui-lang the browser decides as before (test_browser_language_decides_without_a_choice)."""
        html = script_page_for("A-DEMO", "#2563eb", "en").replace("\nboot();", "\n")
        self.assertEqual(self.open("", "ko-KR", html).evaluate("LANG"), "en")
        self.assertEqual(self.open("", "ko-KR", html, saved="ko").evaluate("LANG"), "ko")
        html = script_page_for("A-DEMO", "#2563eb", "ko").replace("\nboot();", "\n")
        self.assertEqual(self.open("", "en-US", html).evaluate("LANG"), "ko")

    def test_a_refused_page_reopens_once_in_the_saved_language(self):
        """The refused first screen (web/errors.py) is Korean by the server's rule, but this device saved English: its
        one-line script reopens /?lang=en, which the server answers in English, and it stops there."""
        context = self.browser.new_context(locale="ko-KR")
        self.addCleanup(context.close)
        context.add_init_script("try{localStorage.setItem('limnLang','en')}catch(e){}")
        page = context.new_page()
        seen = []

        def answer(route):
            """The refused page in the language its query asks for, else Korean (the server's rule here)."""
            url = route.request.url
            seen.append(url)
            lang = "en" if url.endswith("?lang=en") else "ko"
            e = HTTPError(403, "x", reason="not_member", page=("not-member", {"login": "eve@example.com"}))
            route.fulfill(content_type="text/html", body=error_page_html(e, lang, UI_EN))

        page.route("**/*", answer)
        page.goto("http://viewer.test/")
        page.wait_for_url("http://viewer.test/?lang=en")
        page.wait_for_load_state()
        self.assertEqual(page.evaluate("document.documentElement.lang"), "en")
        self.assertEqual(seen, ["http://viewer.test/", "http://viewer.test/?lang=en"])


class ComposedMessages(unittest.TestCase):
    """translateTemplate(): Korean template in ko, the table's English template (or plural form) in en."""

    def run_js(self, lang, body):
        """Run the viewer's real translate/translateTemplate under node in lang; the JSON of body."""
        if not shutil.which("node"):
            self.skipTest("node not available")
        js = "\n".join(
            [
                "var LANG=%s,I18N_EN=%s;" % (json.dumps(lang), json.dumps(UI_EN, ensure_ascii=False)),
                extract_js_fn("translate"),
                extract_js_fn("translateTemplate"),
                "console.log(JSON.stringify(%s));" % body,
            ]
        )
        return json.loads(run_node(js))

    def test_korean_fills_the_key_itself(self):
        out = self.run_js(
            "ko",
            "[translateTemplate('{n}쪽',{n:1}),translateTemplate('{n}쪽',{n:25}),translateTemplate('{name}님 확인 필요',{name:'Bob'}),translateTemplate('검토 대기 {n}',{n:6}),"
            "translateTemplate('#{id}{p} 같은 범위',{id:4,p:'와'}),translate('완료'),translateTemplate('없는 키 {x}',{x:1})]",
        )
        self.assertEqual(out, ["1쪽", "25쪽", "Bob님 확인 필요", "검토 대기 6", "#4와 같은 범위", "완료", "없는 키 1"])

    def test_english_uses_templates_and_plurals(self):
        out = self.run_js(
            "en",
            "[translateTemplate('{n}쪽',{n:1}),translateTemplate('{n}쪽',{n:25}),translateTemplate('{page}쪽',{page:3}),translateTemplate('{name}님 확인 필요',{name:'Bob'}),"
            "translateTemplate('{n}시간 전',{n:22}),translateTemplate('{n}일 전',{n:1}),translateTemplate('이전 {n}건 보기',{n:2}),translateTemplate('#{id}{p} 같은 범위',{id:4,p:'와'}),"
            "translate('완료'),translateTemplate('없는 키 {x}',{x:1})]",
        )
        self.assertEqual(
            out,
            [
                "1 p.",
                "25 pp.",
                "p. 3",
                "Needs Bob's review",
                "22 hr ago",
                "1 day ago",
                "Show 2 earlier",
                "Same range as #4",
                "Done",
                "없는 키 1",
            ],
        )

    def test_english_says_one_as_one(self):
        """A count of 1 takes the singular in what the status line, the outline, a card and the access screen say: '1
        offline pin', not '1 offline pins'. 2 keeps the plural."""
        cases = [
            ("오프라인 핀 {n}개 · 연결되면 반영합니다", {}, "offline pin"),
            ("오프라인 핀 {n}개 · {h}개는 확인이 필요합니다", {"h": 1}, "offline pin"),
            ("오프라인 핀 {n}개를 아직 보내지 못했습니다 — 연결되면 다시 보냅니다", {}, "offline pin"),
            (
                "오프라인 핀 {n}개는 반영하지 못했습니다 — 쌓인 핀 목록에서 까닭을 보고 다시 찍거나 버리세요",
                {},
                "offline pin",
            ),
            ("결과 {n}개", {}, "result"),
            ("화면에서 관리 중 · 멤버 {n}명", {}, "member"),
            (
                "목차 항목 {n}개를 생략했습니다 — 읽는 한도는 {max}개, {depth}단계입니다",
                {"max": 9, "depth": 9},
                "entry",
            ),
            (
                "생략한 목차 항목 {n}개는 검색하지 않았습니다 — 읽는 한도는 {max}개, {depth}단계입니다",
                {"max": 9, "depth": 9},
                "entry",
            ),
            ("#{id} 줄 {delta} 이동", {"id": 4, "delta": "+1"}, "line"),
            ("줄 {delta} 이동", {"delta": "-1"}, "line"),
            ("HTML {lines}줄 · 그리지 않습니다", {"lines": 1}, "line"),
            ("문서 {n}개", {}, "document"),
            ("파일 {n}개", {}, "file"),
        ]
        calls = [[key, {**values, "n": n}] for key, values, _ in cases for n in (1, 2)]
        out = self.run_js("en", "%s.map(([key,values])=>translateTemplate(key,values))" % json.dumps(calls))
        for (key, _, noun), one, two in zip(cases, out[::2], out[1::2], strict=True):
            plural = {"entry": "entries"}.get(noun, noun + "s")
            with self.subTest(key=key):
                self.assertRegex(one, r"\b%s\b" % noun)
                self.assertNotRegex(one, r"\b1 (?:\w+ ){0,2}%s\b" % plural)
                self.assertRegex(two, r"\b%s\b" % plural)


def pick_warning_sentences():
    """The Korean sentences a pick's `warn` is made of (location_http.PICK_WARNINGS), as templates: each %d / %.0f
    becomes {x}."""
    return {re.sub(r"%(?:\.0f|d)", "{x}", s).replace("%%", "%") for s in location_http.PICK_WARNINGS.values()}


class PickWarnings(unittest.TestCase):
    """The pick's `warn` is a Korean UI hint (not an error body) that the server composes from up to three sentences.
    warnText() shows it in English by matching each sentence to its template in PICK_WARNS and filling it via translateTemplate()."""

    def run_js(self, lang, body):
        """Run the viewer's real translate/translateTemplate/warnText (and its PICK_WARNS table) under node in lang; the JSON of body."""
        if not shutil.which("node"):
            self.skipTest("node not available")
        table = js_const("PICK_WARNS")
        js = "\n".join(
            [
                "var LANG=%s,I18N_EN=%s;" % (json.dumps(lang), json.dumps(UI_EN, ensure_ascii=False)),
                table,
                extract_js_fn("translate"),
                extract_js_fn("translateTemplate"),
                extract_js_fn("templatePattern"),
                extract_js_fn("warnText"),
                "console.log(JSON.stringify(%s));" % body,
            ]
        )
        return json.loads(run_node(js))

    def test_every_server_sentence_has_a_template_with_english(self):
        """Each warning sentence of location_http.PICK_WARNINGS is in PICK_WARNS (placeholders aside) and in the table."""
        table = helpers_js.declaration_init(HTML, "PICK_WARNS")
        templates = re.findall(r"'((?:[^'\\]|\\.)*)'", table)
        self.assertEqual(sorted(re.sub(r"\{\w+\}", "{x}", t) for t in templates), sorted(pick_warning_sentences()))
        self.assertEqual([t for t in templates if not isinstance(UI_EN.get(t), str)], [])

    def test_english_translates_each_joined_sentence(self):
        """A warning of three joined sentences, with its numbers, comes out as three English sentences, no Hangul."""
        warn = (
            "화면의 PDF 가 지금 원고보다 낡았습니다 — [PDF 재빌드] 뒤에 다시 고르세요. "
            "이 영역은 원문 대조가 약합니다(23%). 줄 범위를 눈으로 확인하세요. 빌드 중이라 결과가 흔들릴 수 있습니다."
        )
        out = self.run_js(
            "en",
            "[warnText(%s),warnText('두 경로가 다른 곳을 가리킵니다(L12 / L480). 확인이 필요합니다.'),"
            "warnText(''),warnText('모르는 문장입니다.')]" % json.dumps(warn, ensure_ascii=False),
        )
        self.assertFalse(HANGUL.search(out[0]), out[0])
        self.assertIn("23%", out[0])
        self.assertIn("L12", out[1])
        self.assertIn("L480", out[1])
        self.assertFalse(HANGUL.search(out[1]), out[1])
        self.assertEqual(out[2:], ["", "모르는 문장입니다."])

    def test_korean_shows_the_server_warning_unchanged(self):
        """ko: exactly the server's text."""
        warn = (
            "이 영역은 원문 대조가 약합니다(23%). 줄 범위를 눈으로 확인하세요. 빌드 중이라 결과가 흔들릴 수 있습니다."
        )
        self.assertEqual(self.run_js("ko", "warnText(%s)" % json.dumps(warn, ensure_ascii=False)), warn)


def server_line_sentences():
    """The Korean lines the server writes into a build's log, a comparison PDF's notes and a comparison's failure, as
    templates with {x} for each value: every Korean string of the modules that write them, documentation aside. The
    answers' refusals (builds/answer.py, builds/http.py) have a reason code of their own, so only the failures' table
    of builds/answer.py, the two failures that share a code and the pick refusal that shares one are taken from the
    modules of answers."""
    package = Path(build_answer.__file__).parents[1]
    modules = [path for path in sorted((package / "builds").glob("*.py")) if path.name not in ("answer.py", "http.py")]
    modules += [package / "revisions" / "execution.py", package / "platform" / "process.py"]
    said = [*build_answer.BUILD_FAILURES.values(), revision_answer.FONTS_MISSING, revision_answer.LUA_NEEDED]
    said.append(location_http.PICK_REFUSALS[SourceNotNamed][0])
    for module in modules:
        tree = ast.parse(module.read_text(encoding="utf-8"))
        documentation = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
        }
        said += [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in documentation
            and HANGUL.search(node.value)
        ]
    return {re.sub(r"%[sd]|\{\w+\}", "{x}", sentence).strip() for sentence in said}


class ServerLines(unittest.TestCase):
    """What the server writes in Korean around words of its own - why a build failed and what to do about it, what a
    comparison PDF does not show - reads in English on the English screen (serverLines)."""

    def shown(self, lang, *texts):
        """What the viewer's serverLines() makes of each text in the language lang."""
        if not shutil.which("node"):
            self.skipTest("node not available")
        js = "\n".join(
            [
                "var LANG=%s,I18N_EN=%s;" % (json.dumps(lang), json.dumps(UI_EN, ensure_ascii=False)),
                js_const("SERVER_LINES"),
                *map(extract_js_fn, ("translate", "translateTemplate", "templatePattern", "serverLines")),
                "console.log(JSON.stringify(%s.map(serverLines)));" % json.dumps(texts, ensure_ascii=False),
            ]
        )
        return json.loads(run_node(js))

    def test_every_line_the_server_writes_has_a_template_with_english(self):
        """The templates of SERVER_LINES are the server's sentences, no more and no fewer, and each has English."""
        templates = re.findall(r"'((?:[^'\\]|\\.)*)'", helpers_js.declaration_init(HTML, "SERVER_LINES"))
        self.assertEqual(sorted(re.sub(r"\{\w+\}", "{x}", one) for one in templates), sorted(server_line_sentences()))
        self.assertEqual([one for one in templates if not isinstance(UI_EN.get(one), str)], [])

    def test_the_english_screen_says_why_a_word_document_was_not_drawn_and_what_to_do(self):
        """The guidance inside a failure's line is put into English too, and the command to run stays."""
        guidance = "문서를 그리는 도구가 없습니다. Docker를 설치하고 켠 뒤 터미널에서 `limn para setup`을 실행하세요."
        log = build_answer.BUILD_FAILURES["word"].format(detail=guidance)
        [said] = self.shown("en", log)
        self.assertFalse(HANGUL.search(said), said)
        self.assertIn("Word", said)
        self.assertIn("`limn para setup`", said)
        self.assertEqual(self.shown("ko", log), [log])

    def test_only_the_lines_of_the_server_change_in_a_log(self):
        """The compiler's own lines stay as they came, wherever the server's line stands."""
        log = (
            build_answer.BUILD_FAILURES["timeout"]
            + "\n! Undefined control sequence.\nl.7 \\제목\n[시간 초과 300초 — 빌드를 중단했습니다]"
        )
        [said] = self.shown("en", log)
        first, *own, last = said.split("\n")
        self.assertEqual(own, ["! Undefined control sequence.", "l.7 \\제목"])
        self.assertFalse(HANGUL.search(first + last), said)
        self.assertIn("300", last)

    def test_a_comparisons_notes_keep_the_names_they_carry(self):
        """A note names files and commands of the manuscript: those stay as they are, also when they are Korean or look
        like a template's place."""
        [said] = self.shown("en", execution.UNMARKED_FILES_NOTE % "그림/{files}.tex, $&.tex")
        self.assertTrue(said.endswith(": 그림/{files}.tex, $&.tex"), said)
        self.assertFalse(HANGUL.search(said.replace("그림/", "")), said)

    def test_a_comparison_that_misses_a_font_names_it_in_english(self):
        """The failures that share compile_failed's code are more exact than that code's English."""
        missing = {"error": revision_answer.FONTS_MISSING % "Noto Serif KR", "reason": "compile_failed"}
        other = {"error": "비교 PDF 컴파일에 실패했습니다.", "reason": "compile_failed"}
        js = "%s\nconsole.log(JSON.stringify(%s.map(errText)));" % (
            js_i18n("en"),
            json.dumps([missing, other], ensure_ascii=False),
        )
        named, general = json.loads(run_node(js))
        self.assertIn("Noto Serif KR", named)
        self.assertFalse(HANGUL.search(named), named)
        self.assertEqual(general, UI_EN["reason:compile_failed"])


TEX = (
    "\\documentclass{article}\n\\begin{document}\n"
    + "".join("Line %d of the demo manuscript.\n" % i for i in range(3, 40))
    + "\\end{document}\n"
)
# Bob Lee, not the Bob Park of helpers_access: the tests below assert on this name.
BOB_LEE = {"login": "bob@example.com", "name": "Bob Lee"}
SEOJUN = {"login": "seojun@example.com", "name": "김서준"}
VERA = {"login": "vera@example.com", "name": "Vera Park"}  # a view-only member: her changes are refused (403)
# User content in the fixture: document tab names, a note, a reply and a person's name in Korean. Everything
# else on screen is chrome and must be English in English mode. '한국어' is the switch back to Korean.
USER_TEXT = ("본문", "답변서", "이 문장을 다듬어 주세요", "표 설명을 줄였습니다", "김서준")
CHROME_ALLOWED = ("한국어",)
# Every visible text node with Hangul, the placeholders and the tab title. user = the node sits under translate="no", where
# the viewer draws what people wrote (document names, notes, authors, thread posts) and never translates it; the tab title
# is composed by docTitle() from the document's name and is never touched by the translator either.
VISIBLE_HANGUL_JS = """() => {
  const out=[]; const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT); let n;
  const vis=el=>{if(!el||!el.getClientRects().length)return false; const cs=getComputedStyle(el); return cs.visibility!=='hidden'&&cs.display!=='none';};
  while((n=w.nextNode())){const t=n.nodeValue.trim(); if(t&&/[가-힣]/.test(t)&&vis(n.parentElement)&&!n.parentElement.closest('.av'))   // .av = a person's initial
    out.push({t, user:n.parentElement.translate===false, where:(n.parentElement.id||n.parentElement.className||n.parentElement.tagName)});}
  document.querySelectorAll('input[placeholder],textarea[placeholder]').forEach(e=>{if(vis(e)&&/[가-힣]/.test(e.placeholder))out.push({t:e.placeholder,user:false,where:e.id||'placeholder'});});
  out.push({t:document.title,user:true,where:'title'});
  return out;}"""


def chrome_hangul(found: list[dict[str, object]], user_text: tuple[str, ...] = USER_TEXT) -> list[str]:
    """Items whose text still has Hangul once the allowed chrome strings and - only where the item is user text (under
    translate="no") - what people wrote are removed. A person's words shown outside translate="no" count as chrome: the
    translator would rewrite them the moment they read like a UI word."""
    bad = []
    for x in found:
        rest = str(x["t"])
        for u in (user_text if x["user"] else ()) + CHROME_ALLOWED:
            rest = rest.replace(u, "")
        if HANGUL.search(rest):
            bad.append("%s :: %s" % (x["where"], str(x["t"])[:80]))
    return bad


class EnglishChrome(ChromiumTestCase):
    """The real viewer against a real (in-process) server, in English: no Hangul left in the chrome.

    Requests are routed from Chromium straight into the request handler over a socketpair (no port is opened),
    with a tailnet identity, so the chrome shows a person, an agent, open/claimed/question/review/done/dropped
    pins, threads with relative times, @mentions and two documents."""

    @classmethod
    def setUpClass(cls):
        """Start Chromium, write the demo state (people, pins in every state, two documents) and serve its page."""
        super().setUpClass()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.make_state(Path(cls.tmp.name))
        serve_viewer("Demo", "#2563eb", ps)

    @classmethod
    def tearDownClass(cls):
        """Put the server copy's page and document list back, remove the state, close Chromium."""
        serve_viewer("원고", config.ACCENT_PALETTE[0], ps)
        ps.APP.set_docs(None)
        cls.tmp.cleanup()
        super().tearDownClass()

    @classmethod
    def make_state(cls, root):
        """Build a two-document instance with mixed identities, roles, pin states, and ages for localized viewer checks."""
        src = root / "ms"
        src.mkdir()
        for name in ("main.tex", "reply.tex"):
            (src / name).write_text(TEX, encoding="utf-8")
        (root / "state").mkdir()
        config = run_config(src, src / "main.tex", root / "state", label="Demo")
        ps.APP = ApplicationFixture(
            config, ps.new_runtime(ps.serve_viewer(ps.read_viewer(), config.label, config.accent, config.ui_lang))
        )
        ps.Handler.app = ps.APP.web
        fresh_runtime(ps)
        C = ps.APP.C
        ps.APP.set_docs(startup_documents.make_docs(["ms=본문:main.tex", "rr=답변서:reply.tex"], src, ps.APP.C.paths))
        ps.APP.init_seq()
        page = blank_png(1275, 1650)  # a letter page at 150 dpi
        for D in ps.APP.docs:
            pages = D.dir / "pages-20260925100000"
            pages.mkdir(parents=True)
            for i in (1, 2, 3):
                (pages / ("page-%d.png" % i)).write_bytes(page)
            (D.dir / "pages.cur").write_text(pages.name)
            (D.dir / "built_at.txt").write_text("2026-09-25 10:00:00")
            (D.dir / "head.txt").write_text("abc1234")
        agent = dict(LOCAL_ACTOR)
        for who in (ALICE_ACTOR, BOB_LEE, SEOJUN):
            ps.APP.people_directory.record(who)
        member_state.member_add(C.state, VERA["login"], "viewer", VERA["name"], cli_audit(C.state))
        ms, rr = ps.APP.docs

        def add(lo, hi, note, actor, **kw):
            d = dict(file=str(C.main), lo=lo, hi=hi, page=1 + lo // 20, note=note, **kw)
            return add_pin(d, actor, ps).record["id"]

        claimed = add(4, 5, "Tighten this sentence", ALICE_ACTOR)
        ps.APP.pin_claims.claim_pin(
            claimed,
            post_authority(ps.APP.pin_claims.context().store, agent, "claim", claimed),
            *claims_input.parse_claim_body({"eta_min": 10}),
        )
        korean = add(8, 9, "이 문장을 다듬어 주세요", SEOJUN)
        ps.APP.pin_lifecycle.reply_pin(
            korean, "Working on it", post_authority(ps.APP.pin_lifecycle.context().store, ALICE_ACTOR, "reply", korean)
        )
        add(12, 16, "Is this the right table? @Bob Lee", ALICE_ACTOR, kind_req="question", mentions=[BOB_LEE["login"]])
        add(4, 5, "Same spot again", BOB_LEE)
        add(20, 21, "Ask Bob about the wording", ALICE_ACTOR, assignee=BOB_LEE["login"])
        add(22, 23, "Agent note", agent)
        for author in (ALICE_ACTOR, BOB_LEE):
            pid = add(24, 25, "Shorten the caption", author)
            ps.APP.pin_lifecycle.close_pin(
                pid,
                post_authority(ps.APP.pin_lifecycle.context().store, agent, "close", pid),
                CloseRequest(reply="표 설명을 줄였습니다", ref="PR #7"),
            )
        done = add(26, 27, "Fix the unit", ALICE_ACTOR)
        ps.APP.pin_lifecycle.close_pin(
            done, post_authority(ps.APP.pin_lifecycle.context().store, ALICE_ACTOR, "close", done), CloseRequest()
        )
        dropped = add(28, 29, "Wrong spot", ALICE_ACTOR)
        ps.APP.pin_trash.drop_pin(
            dropped, post_authority(ps.APP.pin_trash.context().store, ALICE_ACTOR, "drop", dropped)
        )
        add_pin(
            dict(file=str(src / "reply.tex"), lo=4, hi=5, page=1, note="Reply letter wording"), ALICE_ACTOR, ps, doc=rr
        ).record["id"]

        def age(rows):  # threads and pins from yesterday and a few hours ago, so relative times show
            for i, r in enumerate(rows):
                r["at"] = "2026-09-2%d 09:%02d:00" % (3 + i % 2, i)
                for m in r.get("thread") or []:
                    m["at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3 * 3600))

        edit_stored(age, ps)

    def talk(self, raw):
        a, b = socket.socketpair()
        t = threading.Thread(target=lambda: (ps.Handler(b, ("127.0.0.1", 0), None), b.close()), daemon=True)
        t.start()
        a.sendall(raw)
        shut_wr(a)
        a.settimeout(20)
        out = b""
        while True:
            chunk = a.recv(65536)
            if not chunk:
                break
            out += chunk
        a.close()
        t.join(20)
        head, _, body = out.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        hdrs = dict((k.strip().lower(), v.strip()) for k, _, v in (ln.partition(":") for ln in lines[1:]))
        return int(lines[0].split()[1]), hdrs, body

    def route(self, route):
        """Serve one browser request from the in-process handler as the test's person (self.who, Alice by default), or
        with a canned (status, body) from self.canned for a path that needs state this fixture does not build."""
        req = route.request
        u = urlparse(req.url)
        if u.netloc != "viewer.test":
            return route.abort()
        canned = getattr(self, "canned", {}).get(u.path)
        if canned:
            return route.fulfill(status=canned[0], content_type="application/json", body=json.dumps(canned[1]))
        who = getattr(self, "who", ALICE_ACTOR)
        body = req.post_data_buffer or b""
        h = {"Host": "127.0.0.1:18999", "Tailscale-User-Login": who["login"], "Tailscale-User-Name": who["name"]}
        if req.headers.get("content-type"):
            h["Content-Type"] = req.headers["content-type"]
        if body:
            h["Content-Length"] = str(len(body))
        if req.method == "POST":
            h["Origin"] = "http://127.0.0.1:18999"
        raw = (
            "%s %s HTTP/1.1\r\n" % (req.method, u.path + ("?" + u.query if u.query else ""))
            + "".join("%s: %s\r\n" % kv for kv in h.items())
            + "\r\n"
        ).encode("latin-1") + body
        code, hdrs, data = self.talk(raw)
        route.fulfill(
            status=code, headers={"content-type": hdrs.get("content-type", "application/octet-stream")}, body=data
        )

    def open(self, lang, **device):
        """Open the viewer in lang on a new context and return the page once boot() has finished and it has settled."""
        context = self.browser.new_context(**device)
        self.addCleanup(context.close)
        watch_idle(context)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", self.route)
        page.goto("http://viewer.test/?lang=%s#doc=ms" % lang)
        page.wait_for_function(booted(6) + "&&REVIEW_ALL.length===2", timeout=20000)
        settle(page)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        return page

    def assert_english(self, page, where, user_text=USER_TEXT):
        bad = chrome_hangul(page.evaluate(VISIBLE_HANGUL_JS), user_text)
        self.assertEqual(bad, [], "Hangul left in the English chrome (%s)" % where)

    def open_with_ui_words(self) -> "tuple[Page, dict[str, Any]]":
        """Open the English viewer with the fixture's second document named '그림' and the Korean pin's note and first reply
        reading '완료', its author named '검토 대기' and a box on page 1 (so it has a mark), through canned /api/docs and
        /api/pins answers built from the live ones. Returns the page and that pin."""
        probe = self.open("en", viewport={"width": 1400, "height": 850})
        docs = probe.evaluate("fetch('/api/docs').then(r=>r.json())")
        pins = probe.evaluate("fetch('/api/pins?all=1').then(r=>r.json())")
        for d in docs["docs"]:
            if d["key"] == "rr":
                d["name"] = "그림"
        pin = next(p for p in pins if p.get("note") == "이 문장을 다듬어 주세요")
        pin["note"] = "완료"
        pin["author"] = dict(pin["author"], name="검토 대기")
        pin["thread"][0]["text"] = "완료"
        pin["frac"] = [0.2, 0.3, 0.4, 0.05]
        self.canned = {"/api/docs": (200, docs), "/api/pins": (200, pins)}
        self.addCleanup(lambda: setattr(self, "canned", {}))
        return self.open("en", viewport={"width": 1400, "height": 850}), pin

    def test_a_description_and_a_notification_message_quote_user_text_as_written(self):
        """en: the mark's description '#N · 완료' (its note) and the notification's status-line message 'Pin #N · 그림' (the
        document's name) were translated a second time on screen - the description box and the message's text re-ran the
        table, splitting at ' · ', and read '#N · Done' and 'Pin #N · Figure'. A UI description still shows in English."""
        page, pin = self.open_with_ui_words()

        def tip(sel: str) -> str:
            """The description box's text once sel's description is shown and the translator has had its turn."""
            page.evaluate("s=>showTip(document.querySelector(s))", sel)
            settle(page)
            return str(page.evaluate("document.querySelector('#tip').textContent"))

        self.assertEqual(tip('.mark[data-pin="%d"] [data-act=mark-jump]' % pin["id"]), "#%d · 완료" % pin["id"])
        self.assertFalse(HANGUL.search(tip("#btn-fit")))
        page.evaluate("NOTICES.forEach(n=>endNotice(n,false))")
        page.bring_to_front()
        page.evaluate(
            "id=>notifyShow({type:'replied',pin:id,doc:'rr',doc_name:'그림',seq:99,"
            "by:{login:'bob@example.com',name:'Bob Lee'},excerpt:'완료'})",
            pin["id"],
        )
        page.wait_for_function("LINE.length===1")
        settle(page)
        title, desc, said = page.evaluate(
            "[LINE[0].title,LINE[0].desc,document.querySelector('#status .st-sr').textContent]"
        )
        self.assertEqual(title, "Pin #%d · 그림" % pin["id"])
        self.assertTrue(desc.endswith(": 완료") and not HANGUL.search(desc[: -len("완료")]), desc)
        self.assertEqual(said, title + " · " + desc)  # as drawn and read out: not translated again

    def test_user_text_reads_as_written_even_when_it_is_a_ui_word(self):
        """en: a document named '그림' (the table's word for 'Figure'), a note and a reply that read '완료' ('Done') and an
        author named '검토 대기' ('Awaiting review') stay as written - in the nav link, the documents sheet, the card, its
        preview, its thread and its author. The translator rewrote every text node that matched the table, so the tabs read
        '본문 · Figure · …' (UX audit P6, docs/handbook/viewer.md §뷰어 규칙을 바꿀 때)."""
        page, pin = self.open_with_ui_words()
        page.evaluate("id=>{OPEN_CARDS.add(id); drawPins(); openNavigationSheet();}", pin["id"])
        settle(page)
        got = page.evaluate(
            """id => {const c = document.querySelector('.pin[data-id="' + id + '"]'), t = s => (c.querySelector(s) || {}).textContent;
              return {link: document.querySelector('#doc-links [data-doc=rr]').textContent, sheet: document.querySelector('#nav-sheet [data-doc=rr] .nm').textContent,
                note: t('.note'), sum: c.querySelector('.sum').lastChild.textContent, post: t('.msg-t'), author: t('.note-h b')};}""",
            pin["id"],
        )
        self.assertEqual(
            got,
            {
                "link": "그림3 pp.",
                "sheet": "그림",
                "note": "완료",
                "sum": "완료",
                "post": "완료",
                "author": "검토 대기",
            },
        )
        self.assert_english(page, "user text that reads like UI words", USER_TEXT + ("그림", "완료", "검토 대기"))

    def test_a_card_that_moved_by_one_line_says_line(self):
        """The badge of a pin whose lines the server moved: '+1' and '-1' are one line, '+2' two."""
        page = self.open("en", viewport={"width": 1400, "height": 850})
        said = page.evaluate(
            """() => ['+1', '-1', '+2'].map(delta => {const box = document.createElement('div');
              setHtml(box, card({...OPEN_ALL[0], sync: 'moved ' + delta}));
              return [...box.querySelectorAll('.tags .badge')].map(badge => badge.textContent).find(text => /Moved/.test(text));})"""
        )
        self.assertEqual(said, ["Moved +1 line", "Moved -1 line", "Moved +2 lines"])

    def test_desktop_chrome_is_english(self):
        page = self.open("en", viewport={"width": 1400, "height": 850})
        self.assert_english(page, "desktop list")
        page.click("#sheet-tabs [data-sec=done]")
        page.evaluate("SHOW_ALL=true; drawPins()")
        page.evaluate("document.querySelectorAll('.th-more').forEach(b=>b.click())")
        self.assert_english(page, "desktop archive, all documents")
        page.click("#trash-link")
        page.wait_for_selector("#trash[open]")
        self.assert_english(page, "desktop Trash")
        page.click("#trash [data-act=trash-close]")
        page.evaluate("openEdit(PINS.find(p=>p.note==='Tighten this sentence').id)")
        settle(page)
        self.assert_english(page, "desktop edit")
        page.click("#sheet-tabs [data-sec=review]")
        page.evaluate("openReply(REVIEW_ALL[0].id)")
        page.fill("#review-pins textarea.r-text", "x")
        self.assert_english(page, "desktop reply on a pin awaiting review (outcome line, keep state)")

    def test_touch_chrome_is_english(self):
        for name, device in (
            ("fold", {"viewport": {"width": 842, "height": 758}, "is_mobile": True, "has_touch": True}),
            ("phone", {"viewport": {"width": 384, "height": 832}, "is_mobile": True, "has_touch": True}),
        ):
            with self.subTest(device=name):
                page = self.open("en", **device)
                self.assert_english(page, name)
                page.evaluate("setSide(true)")
                settle(page)
                self.assert_english(page, name + " panel open")
                if page.is_visible("#bar1 #sheet-tabs"):
                    page.click("#btn-side")
                page.click("#btn-more")
                self.assert_english(page, name + " more menu")

    def error_banners(self, lang):
        """Drive the common refusals through the viewer's own functions and collect each error message - a banner, or
        the status line where the banner's place is not on screen - as (reason, the server's Korean error text, the
        message's title, its description). The requests are refused, so the shared fixture state never changes."""
        page = self.open(lang, viewport={"width": 1400, "height": 850})
        pid = page.evaluate("PINS.find(p=>p.note==='Tighten this sentence').id")
        scope = revision_answer.scope_http_error(ScopeUnreadable())  # built by the worker; no git in this fixture
        self.canned = {"/api/revision-build": (scope.code, scope.body)}
        self.addCleanup(lambda: (setattr(self, "canned", {}), setattr(self, "who", ALICE_ACTOR)))
        cases = (
            (
                "viewer_only",
                "보기 권한(viewer)만 있는 계정입니다 — 핀·답글·닫기 같은 변경은 할 수 없습니다.",
                VERA,
                "closePin(%d)" % pid,
            ),  # 403: a view-only member presses [완료]
            ("conflict", "conflict", ALICE_ACTOR, "undoAppend(%d,'x',999)" % pid),  # 409: undo with a stale base_rev
            (
                "note_append_too_long",
                "덧붙일 메모가 너무 깁니다(2000자 이하).",
                ALICE_ACTOR,
                "appendToPin(%d,'x'.repeat(2001))" % pid,
            ),  # 400: validation
            (
                "pin_not_found",
                "핀 #999999 이 없습니다.",
                ALICE_ACTOR,
                "undoAppend(999999,'x',0)",
            ),  # 404: the pin is gone
            (
                "scope_failed",
                scope.body["error"],
                ALICE_ACTOR,  # 422: pin-scoped comparison
                "api('POST /api/revision-build',{body:{commit:'a'.repeat(40),doc:'ms',pin:%d},what:'비교 PDF 만들기'})"
                ".catch(()=>{})" % pid,
            ),
        )
        out = []
        for reason, server_text, who, call in cases:
            self.who = who
            page.evaluate("NOTICES.forEach(n=>endNotice(n,false))")
            page.evaluate("async()=>{await %s;}" % call)
            # a banner where its place is on screen, else the status line (docs/handbook/viewer.md §알림 자리, rule 1)
            page.wait_for_function("[...NOTICES.values()].some(n=>n.kind==='err')")
            title, desc = page.evaluate(
                "(()=>{const n=[...NOTICES.values()].filter(n=>n.kind==='err').pop();"
                "const e=n.el||document.querySelector('#status');"
                "return e.textContent.includes(n.title)?[n.title,n.desc]:['not drawn',''];})()"
            )
            out.append((reason, server_text, title, desc))
        return page, out

    def test_error_banners_are_english(self):
        """en: each refusal's banner shows the English message for its reason code, with no Hangul left in it."""
        page, banners = self.error_banners("en")
        for reason, _, title, desc in banners:
            with self.subTest(reason=reason):
                self.assertEqual(desc, UI_EN["reason:" + reason])
                self.assertFalse(HANGUL.search(title + desc), (title, desc))
        self.assert_english(page, "after the error banners")

    def test_error_banners_keep_the_server_text_in_korean(self):
        """ko: each refusal's banner shows the server's Korean error text exactly, as before."""
        _, banners = self.error_banners("ko")
        for reason, server_text, _, desc in banners:
            with self.subTest(reason=reason):
                self.assertEqual(desc, server_text)

    def test_the_limn_mark_survives_boot_and_pin_marks(self):
        """After boot has drawn the pins' boxes on the PDF (.mark, removed and redrawn by marks()), the Limn logo is
        still in all three places (the icon in the top bar, the wordmark in the help header and [더보기]'s foot - the
        [더보기] label no longer holds an icon) - a first cut shared the .mark class and lost them. The English help title
        keeps the wordmark before its text."""
        page = self.open("en", viewport={"width": 1400, "height": 850})
        page.evaluate("marks()")
        self.assertEqual(page.evaluate("document.querySelectorAll('svg.limn-mark').length"), 1)
        self.assertEqual(page.evaluate("document.querySelectorAll('#help-h svg.limn-mark-word').length"), 1)
        self.assertEqual(page.evaluate("document.querySelectorAll('#more-foot svg.limn-mark-word').length"), 1)
        self.assertEqual(page.evaluate("document.querySelector('#help-h').textContent"), "— How to use")
        self.assertEqual(
            page.evaluate("document.querySelector('#paper-identity-mark svg').getBoundingClientRect().width"), 24
        )

    def test_korean_default_is_unchanged(self):
        page = self.open("ko", viewport={"width": 1400, "height": 850})
        self.assertEqual(page.evaluate("document.documentElement.lang"), "ko")
        text = page.text_content("body")
        for s in (
            "열린 핀 6",
            "검토 대기 2",
            "3쪽",
            "Bob Lee님 확인 필요",
            "내 확인 차례",
            "로컬/에이전트",
            "변경 보기",
            "3시간 전",
            "PDF 재빌드",
        ):
            self.assertIn(s, text)
        self.assertRegex(page.title(), r"^Limn · Demo · 본문 · 열린 6 · 검토 2$")
        self.assertEqual(page.text_content('#page-pop label[for="page-pop-in"]'), "쪽 이동")

    def test_toolbar_fits_one_row_in_both_languages(self):
        for lang in ("ko", "en"):
            with self.subTest(lang=lang):
                page = self.open(lang, viewport={"width": 1400, "height": 850})
                self.assertEqual(
                    page.evaluate("Math.round(document.querySelector('#right').getBoundingClientRect().width)"), 348
                )
                tops = page.evaluate(
                    "[...document.querySelectorAll('#bar1>*,#bar1>:is(.bar-l,.bar-r)>*')]"
                    ".filter(e=>e.getClientRects().length&&!e.classList.contains('sp'))"
                    ".map(e=>Math.round(e.getBoundingClientRect().top))"
                )
                self.assertEqual(len(tops), 6)  # Rebuild, zoom out/in, actual size, fit and menu.
                self.assertEqual(len(set(tops)), 1, tops)
                self.assertFalse(
                    page.evaluate(
                        "[...document.querySelectorAll('#bar1 button')].some(b=>b.scrollWidth>b.clientWidth+1)"
                    )
                )
                self.assertEqual(page.locator("#bar1 input").count(), 0)
                icon = page.locator("#btn-rebuild .ic-refresh-cw")
                self.assertTrue(icon.is_visible())
                self.assertFalse(page.locator("#btn-rebuild .lbl").is_visible())
                self.assertEqual(
                    page.locator("#btn-rebuild").evaluate("e=>getComputedStyle(e).borderColor"), "rgba(0, 0, 0, 0)"
                )


class HelpSaysWhereThingsAre(unittest.TestCase):
    """What the help dialog says about the tools window and about closing a pin, in both languages."""

    #: Control in the tools window: its Korean and its English name in the help text.
    TOOLS = {
        'data-act="theme"': ("테마", "Theme"),
        'data-act="lang"': ("언어", "language"),
        'id="m-notify"': ("알림", "notifications"),
        'id="update-check"': ("업데이트 확인", "Check for updates"),
        'data-act="zoom-out"': ("배율", "zoom"),
        'id="m-marks"': ("핀 표시", "pin marks"),
        'id="m-split"': ("나란히 보기", "Side by side"),
        'data-act="reload"': ("핀 다시 읽기", "Reload pins"),
        'id="m-trash"': ("휴지통", "Trash"),
        'id="m-rebuild"': ("재빌드", "rebuilding"),
        'id="m-download"': ("내려받기", "downloading"),
    }
    #: Tools group: its Korean and its English name, as the window's own tabs and the help text write them.
    GROUPS = {"view": ("[보기]", "[View]"), "pins": ("[핀]", "[Pin]"), "document": ("[문서]", "[Document]")}

    def row(self, term):
        """The Korean text of the help table row whose first cell is `term`."""
        found = re.search(rf"<tr><td>(?:<kbd>)?{term}(?:</kbd>)?</td><td>(.*?)</td>", HTML)
        self.assertIsNotNone(found, term)
        return found[1]

    def test_the_settings_row_puts_each_tool_in_the_group_that_holds_it(self):
        """Every tool the row names stands behind the name of its own group; settings come first, unnamed."""
        korean = self.row("설정")
        for language, text in enumerate((korean, UI_EN[korean])):
            heads = {"settings": 0}
            for group, names in self.GROUPS.items():
                self.assertIn(names[language], text)
                heads[group] = text.index(names[language])
            for control, names in self.TOOLS.items():
                tag = next(line for line in HTML.splitlines() if "data-tools=" in line and control in line)
                before = tag[: tag.index(control)]
                group = re.findall(r'data-tools="(\w+)"', before + tag[tag.index(control) :].split(">")[0])[-1]
                with self.subTest(language=language, control=control):
                    self.assertIn(names[language], text)
                    at = text.index(names[language])
                    self.assertEqual(max((h, g) for g, h in heads.items() if h <= at)[1], group)

    def test_the_first_step_reads_as_a_sentence_in_english(self):
        """The bold "drag" follows the English of the words before it, so those words may not hold the verb."""
        found = re.search(r'<li><span class="kbd-only">([^<]+)<b>([^<]+)</b>([^<]+)</span>', HTML)
        words = [UI_EN.get(part.strip(), part.strip()) for part in found.groups()]
        self.assertEqual(" ".join(words[:2]), "To pick the spot to fix on the PDF, drag")

    def test_a_person_who_closes_a_pin_need_not_be_on_the_tailnet(self):
        """Any person's [완료] is final, with every --auth mode, so the glossary does not name the tailnet."""
        korean = self.row("검토 대기")
        self.assertNotIn("테일넷", korean)
        self.assertNotIn("tailnet", UI_EN[korean])
