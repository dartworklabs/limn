"""The home page's files as the server answers them: GET / and /oauth/authorize, /home.css, /home.js, /sw.js and /home_en.json.

The page is written by hand in page/ and served as it is, but for a few places filled once at the start: the default
language, the content keys of its stylesheet and script, and the font's version. The viewer's design tokens come as a
parameter, for a feature imports nothing of another one: the entry point reads them and hands them over.

The page has two inline scripts: one that sets the theme and the language before the first paint, and one that imports
the module. Its policy allows them by their hashes (limn.web.csp.page_policy) and everything else only from this origin.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from limn.web.csp import page_policy
from limn.web.reply import JSON_TYPE, Reply

ALLOW_PAGE = "/oauth/authorize"  # where an agent's program sends the person; home.js shows its question there
PAGE_DIR = Path(__file__).resolve().parent / "page"
# The tokens' one place that a paper's viewer fills with the instance's colour (limn.viewer.assemble.run_page). The home
# has no label of its own colour, so it takes the primary one.
_ACCENT = "__ACCENT__"
# Every place the page has, each of which must be there: a page that lost one is a packaging defect.
_LANGUAGE, _CSS_KEY, _SCRIPT_KEY, _FONT = "__UI_LANG__", "__HOME_CSS_KEY__", "__HOME_JS_KEY__", "__PRETENDARD_VERSION__"
# Asked for again at every load, and answered 304 while nothing changed (Reply.etag).
_CACHE = "no-cache"


@dataclass(frozen=True)
class HomePage:
    """The home page's files for one run, by the path each is answered at."""

    answers: dict[str, Reply]


def _key(body: bytes) -> str:
    """The first 16 hex digits of a file's SHA-256: its ETag, and the ?v= the page names it with."""
    return hashlib.sha256(body).hexdigest()[:16]


def _text(body: bytes, media: str, csp: str | None = None) -> Reply:
    """One of the files as an answer: packed for a browser that takes it, with a weak tag that names its text."""
    return Reply(200, body, media, _CACHE, etag='W/"%s"' % _key(body), csp=csp, compress=True)


def read_home_page(tokens: str, ui_lang: Literal["ko", "en"] | None, *, font_version: str) -> HomePage:
    """Read the packaged page and fill it for a run.

    tokens is the text of the viewer's css/tokens.css, put in front of the page's own rules. ui_lang is the language for
    a browser that has chosen none; None leaves it to the browser's own. font_version is the ?v= of the bundled
    Pretendard (limn.viewer.assemble.PRETENDARD_VERSION), which the page links at /vendor/pretendard/pretendard.css.

    Called once at the start. A file that is missing or has lost a place raises (OSError, ValueError), so that the
    server does not start with a broken page."""
    css = (tokens.replace(_ACCENT, "var(--primary)") + "\n" + _read("home.css")).encode()
    script = _read("home.js").encode()
    page = _read("index.html")
    filled = {_LANGUAGE: ui_lang or "", _CSS_KEY: _key(css), _SCRIPT_KEY: _key(script), _FONT: font_version}
    for place, value in filled.items():
        if page.count(place) != 1:
            raise ValueError("the home page must have %s once" % place)
        page = page.replace(place, value)
    whole = _text(page.encode(), "text/html; charset=utf-8", page_policy(page))
    return HomePage(
        {
            "/": whole,
            ALLOW_PAGE: whole,
            "/home.css": _text(css, "text/css; charset=utf-8"),
            "/home.js": _text(script, "text/javascript; charset=utf-8"),
            "/sw.js": _text(_read("sw.js").encode(), "text/javascript; charset=utf-8"),
            "/home_en.json": _text(_read("home_en.json").encode(), JSON_TYPE),
        }
    )


def _read(name: str) -> str:
    """A packaged file's text."""
    return (PAGE_DIR / name).read_text(encoding="utf-8")


def home_page_answer(page: HomePage, path: str) -> Reply | None:
    """The answer to a GET of path (without its query), or None when it is not one of the page's files. The handler turns
    it into a 304 when the request names its tag, as it does for every Reply with one."""
    return page.answers.get(path)
