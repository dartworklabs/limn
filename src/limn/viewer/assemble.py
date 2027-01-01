"""The viewer as the server serves it: the page (index.html with its stylesheet parts), its script, the icons and the
message table put together.

viewer_html() and viewer_script() are the whole assembly. They read index.html, the stylesheets in STYLESHEETS and the script
from the viewer folder and fill the build-time placeholders from their arguments - nothing else (no settings, no clock, no
process state), so the same folder and arguments give the same strings, byte for byte. The run-time placeholders
(__LABEL__, __ACCENT__) are left for run_page(), which the composition root calls with the run's label and accent once
they are known (server.start): the template (ViewerFiles) and the served page (ServedViewer) are separate values, and
nothing here runs at import.

Placeholders filled in the page (viewer_html):
- __APP_CSS__: the stylesheets in STYLESHEETS, joined in order without their comments (load_viewer_html).
- __VIEWER_JS_KEY__: the content key of the script (script_key), the ?v= of the page's one <script src="/viewer.js">.
- __PDFJS_VERSION__: the vendored PDF.js version, the ?v= that busts the browser cache for /vendor/pdfjs/.
- __KATEX_VERSION__: the vendored KaTeX version, the ?v= of every /vendor/katex/ URL the Markdown surface asks for.
- __PRETENDARD_VERSION__: the vendored font's version, the ?v= of the stylesheet link to /vendor/pretendard/.
- __LIMN_MARK_16__ / __LIMN_WORDMARK__: the Limn logo's inline SVGs (limn.viewer.mark.MARK_SLOTS) - the icon by the label
  in the top bar, the wordmark in the help header and [더보기]'s foot.
- __LIMN_VERSION__: this Limn's version (limn.__version__), beside the wordmark in [더보기]'s foot.
- __ICON_KEY__: the content key of the icon files (limn.viewer.mark.Brand.key), the ?v= of the favicon links.
- {{ic:<name>}}: one icon as an inline <svg> (icon_svg), the same markup the JS lucideIcon() builds.

Placeholders filled in the script (viewer_script, GET /viewer.js: dist/viewer.js, which tools/build_viewer.mjs builds from
the ES modules under js/ and the repository keeps):
- __PDFJS_VERSION__ / __KATEX_VERSION__: as in the page, for the modules the script import()s.
- __LUCIDE_JSON__: the icon table, for the viewer's JS lucideIcon().
- __UI_EN_JSON__: the ko -> en message table (ui_en.json), for the viewer's I18N_EN.

The service worker (sw.js, GET /sw.js) is read from the same folder by service_worker(), and the Markdown parse worker
(md-parse.mjs, GET /md-parse.mjs) by md_worker(), which fills its __MARKDOWN_IT_VERSION__; each is served on its own.

A missing or malformed viewer file is a packaging defect and raises (OSError / ValueError): the server fails at startup
rather than serve a broken page.
"""

import hashlib
import html
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeAlias

from limn import __version__
from limn.platform.json_parse import is_object
from limn.platform.text import is_text
from limn.viewer.mark import FILES as BRAND_FILES, Brand, Icon, brand

# One entry of the message table: an English string, or plural forms {"one": ..., "other": ...} for a key with {n}.
Message: TypeAlias = str | dict[str, str]
_loads: Callable[[str], object] = json.loads
# The bundled libraries GET /vendor/<library>/<file> serves: PDF.js (default_pdfjs_dir), the Pretendard font
# (default_pretendard_dir), markdown-it (default_markdown_it_dir) and KaTeX (default_katex_dir), plus the Mermaid worker.
# Lucide's icons are inlined in the page, never served.
VendorLibrary: TypeAlias = Literal["pdfjs", "pretendard", "markdown-it", "katex", "mermaid"]


def default_pdfjs_dir() -> Path:
    """Return the package's bundled PDF.js directory."""
    return Path(__file__).resolve().parent.parent / "vendor" / "pdfjs"


def default_markdown_it_dir() -> Path:
    """Return the package's bundled markdown-it directory: the ESM browser build the Markdown parse worker imports
    (vendor/markdown-it/README.md). There is no run setting for another one."""
    return Path(__file__).resolve().parent.parent / "vendor" / "markdown-it"


def default_mermaid_dir() -> Path:
    """Locate the package's standalone diagram worker, with no run-specific override."""
    return Path(__file__).resolve().parent.parent / "vendor" / "mermaid"


def default_katex_dir() -> Path:
    """Return the package's bundled KaTeX directory: the ESM module the page imports to draw a Markdown document's math,
    its stylesheet and its woff2 fonts (vendor/katex/README.md). There is no run setting for another one."""
    return Path(__file__).resolve().parent.parent / "vendor" / "katex"


def default_pretendard_dir() -> Path:
    """Return the package's bundled Pretendard directory: the font's slices and the stylesheet that names them. There is
    no run setting for another one - the viewer's measures are taken in this build (vendor/pretendard/README.md)."""
    return Path(__file__).resolve().parent.parent / "vendor" / "pretendard"


def read_brand() -> Brand:
    """Read packaged logo files; missing or malformed assets refuse startup."""
    return brand({name: (BRAND_DIR / name).read_bytes() for name in sorted(BRAND_FILES)})


def read_viewer() -> "ViewerFiles":
    """Read the viewer template, messages, worker and icons without import-time I/O."""
    messages = load_ui_messages(VIEWER_DIR / "ui_en.json")
    logo = read_brand()
    script = viewer_script(VIEWER_DIR, messages, pdfjs_version=PDFJS_VERSION, katex_version=KATEX_VERSION, icons=LUCIDE)
    template = viewer_html(
        VIEWER_DIR,
        pdfjs_version=PDFJS_VERSION,
        katex_version=KATEX_VERSION,
        pretendard_version=PRETENDARD_VERSION,
        marks=logo.marks,
        icon_key=logo.key,
        icons=LUCIDE,
        version=__version__,
        script_key=script_key(script),
    )
    return ViewerFiles(
        template,
        service_worker(VIEWER_DIR),
        messages,
        logo.icons,
        md_worker(VIEWER_DIR, MARKDOWN_IT_VERSION),
        script,
    )


VIEWER_DIR = Path(__file__).resolve().parent  # this package's folder: index.html, css/, js/
BRAND_DIR = VIEWER_DIR / "brand"
CSS_MARKER = "__APP_CSS__"
# Keep the CSS cascade in this order when inlining the page.
STYLESHEETS = (
    "css/tokens.css",
    "css/frame.css",
    "css/revisions.css",
    "css/side-panel.css",
    "css/components.css",
    "css/composer.css",
    "css/verdict-reason.css",
    "css/verdict-panel.css",
    "css/cards.css",
    "css/suggest.css",
    "css/list.css",
    "css/offline-ui.css",
    "css/review-pick.css",
    "css/overlays.css",
    "css/responsive.css",
    "css/search.css",
    "css/notices.css",
    "css/md-surface.css",
    "css/text-surface.css",
    "css/md-compare.css",
    "css/split.css",
    "css/access.css",
)
# The built script GET /viewer.js serves (load_viewer_script): tools/build_viewer.mjs writes it, the repository keeps it.
VIEWER_SCRIPT = "dist/viewer.js"
# The service worker GET /sw.js serves, beside index.html. A script of its own, never a part of the page.
SERVICE_WORKER = "sw.js"
# The Markdown parse worker GET /md-parse.mjs serves, beside index.html: a module worker of its own (md_worker).
MD_WORKER = "md-parse.mjs"

# PDF.js renders the PDF as vectors in the viewer (vendor/pdfjs/README.md). The version is also the ?v= value that busts the browser cache.
PDFJS_VERSION = "6.5.438"

# markdown-it parses a Markdown document in the parse worker (vendor/markdown-it/README.md). The version is the ?v= the
# worker imports it with, which busts the browser cache.
MARKDOWN_IT_VERSION = "15.2.1"

# KaTeX draws a Markdown document's math in the page (vendor/katex/README.md, ADR-0036 D1). The version is the ?v= of
# the module the page imports, of the stylesheet it links and of every font that stylesheet names, so a cached copy never
# needs revalidating.
KATEX_VERSION = "0.19.1"

# The interface font, Pretendard Variable (vendor/pretendard/README.md). Every URL of it - the stylesheet the page links
# and each slice the stylesheet names - carries this version as its ?v=, so a cached copy never needs revalidating.
PRETENDARD_VERSION = "1.3.9"

# Viewer icons - Lucide (ISC, vendor/lucide/README.md). Only the <svg> inner elements of the icons in use are
# copied verbatim from the npm lucide-static source (only whitespace trimmed). Emoji/default character icons
# (e.g. hourglass, chevron, moon, pencil) are avoided since they render differently across devices and fonts.
LUCIDE_VERSION = "1.47.0"
LUCIDE = {
    "arrow-left": '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
    "arrow-left-right": '<path d="M8 3 4 7l4 4"/><path d="M4 7h16"/><path d="m16 21 4-4-4-4"/><path d="M20 17H4"/>',
    "bell": '<path d="M10.268 21a2 2 0 0 0 3.464 0"/><path d="M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 '
    '13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326"/>',
    "bot": '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
    "chevron-left": '<path d="m15 18-6-6 6-6"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    "chevron-up": '<path d="m18 15-6-6-6 6"/>',
    "circle-check": '<circle cx="12" cy="12" r="10"/><path d="m16 9-5.5 5.5L8 12"/>',
    "circle-question-mark": '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/>'
    '<path d="M12 17h.01"/>',
    "circle-x": '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "columns-2": '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M12 3v18"/>',
    "copy": '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/>'
    '<path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    "diff": '<path d="M12 3v14"/><path d="M5 10h14"/><path d="M5 21h14"/>',
    "download": '<path d="M12 15V3"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/>',
    "at-sign": '<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/>',
    "pin": '<path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>',
    "settings": '<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/><circle cx="12" cy="12" r="3"/>',
    "external-link": '<path d="M15 3h6v6"/><path d="M10 14 21 3"/>'
    '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    "image": '<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/><circle cx="9" cy="9" r="2"/>'
    '<path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>',
    "lock-open": '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>'
    '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
    "unlink": '<path d="m18.84 12.25 1.72-1.71h-.02a5.004 5.004 0 0 0-.12-7.07 5.006 5.006 0 0 0-6.95 0l-1.72 1.71"/>'
    '<path d="m5.17 11.75-1.71 1.71a5.004 5.004 0 0 0 .12 7.07 5.006 5.006 0 0 0 6.95 0l1.71-1.71"/>'
    '<line x1="8" x2="8" y1="2" y2="5"/><line x1="2" x2="5" y1="8" y2="8"/>'
    '<line x1="16" x2="16" y1="19" y2="22"/><line x1="19" x2="22" y1="16" y2="16"/>',
    "file-text": '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    "files": '<path d="M15 2h-4a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V8"/>'
    '<path d="M16.706 2.706A2.4 2.4 0 0 0 15 2v5a1 1 0 0 0 1 1h5a2.4 2.4 0 0 0-.706-1.706z"/>'
    '<path d="M5 7a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h8a2 2 0 0 0 1.732-1"/>',
    "eye": '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/>'
    '<circle cx="12" cy="12" r="3"/>',
    "message-square": '<path d="M22 17a2 2 0 0 1-2 2H6.828a2 2 0 0 0-1.414.586l-2.202 2.202A.71.71 0 0 1 2 21.286V5a2 2 0 0 1 '
    '2-2h16a2 2 0 0 1 2 2z"/>',
    "minus": '<path d="M5 12h14"/>',
    "moon": '<path d="M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268'
    'c.344-.215.825-.004.803.401"/>',
    "move-vertical": '<path d="M12 2v20"/><path d="m8 18 4 4 4-4"/><path d="m8 6 4-4 4 4"/>',
    "move-horizontal": '<path d="m18 8 4 4-4 4"/><path d="M2 12h20"/><path d="m6 8-4 4 4 4"/>',
    "panel-left": '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18"/>',
    "pencil": '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 '
    '.623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/><path d="m15 5 4 4"/>',
    "plus": '<path d="M5 12h14"/><path d="M12 5v14"/>',
    "refresh-cw": '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>'
    '<path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    "rotate-ccw": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
    "rotate-cw": '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>',
    "search": '<path d="m21 21-4.34-4.34"/><circle cx="11" cy="11" r="8"/>',
    "underline": '<path d="M6 4v6a6 6 0 0 0 12 0V4"/><line x1="4" x2="20" y1="20" y2="20"/>',
    "scan-text": '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/>'
    '<path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/>'
    '<path d="M7 8h8"/><path d="M7 12h10"/>'
    '<path d="M7 16h6"/>',
    "square-dashed": '<path d="M5 3a2 2 0 0 0-2 2"/><path d="M19 3a2 2 0 0 1 2 2"/><path d="M21 19a2 2 0 0 1-2 2"/>'
    '<path d="M5 21a2 2 0 0 1-2-2"/><path d="M9 3h1"/><path d="M9 21h1"/><path d="M14 3h1"/><path d="M14 21h1"/>'
    '<path d="M3 9v1"/><path d="M21 9v1"/><path d="M3 14v1"/><path d="M21 14v1"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/>'
    '<path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/>'
    '<path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
    "sun-moon": '<path d="M12 2v2"/><path d="M14.837 16.385a6 6 0 1 1-7.223-7.222c.624-.147.97.66.715 1.248a4 4 0 0 0 '
    '5.26 5.259c.589-.255 1.396.09 1.248.715"/><path d="M16 12a4 4 0 0 0-4-4"/>'
    '<path d="m19 5-1.256 1.256"/><path d="M20 12h2"/>',
    "trash-2": '<path d="M10 11v6"/><path d="M14 11v6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/>'
    '<path d="M3 6h18"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    "triangle-alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/>'
    '<path d="M12 9v4"/><path d="M12 17h.01"/>',
    "wifi-off": '<path d="M12 20h.01"/><path d="M8.5 16.429a5 5 0 0 1 7 0"/><path d="M5 12.859a10 10 0 0 1 5.17-2.69"/>'
    '<path d="M19 12.859a10 10 0 0 0-2.007-1.523"/><path d="M2 8.82a15 15 0 0 1 4.177-2.643"/>'
    '<path d="M22 8.82a15 15 0 0 0-11.288-3.764"/><path d="m2 2 20 20"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
}

ICON_TOKEN_RE = re.compile(r"\{\{ic:([a-z0-9-]+)\}\}")


def icon_svg(name: str, icons: Mapping[str, str] = LUCIDE) -> str:
    """One icon of the table as an inline <svg>. Attributes are kept as-is; size is set by CSS (.ic).
    Produces the same shape as the viewer's JS lucideIcon() (the regression tests compare them). An unknown name raises
    KeyError: a {{ic:...}} token the table lacks is a packaging defect."""
    return (
        '<svg class="ic ic-%s" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">%s</svg>'
        % (name, icons[name])
    )


def load_ui_messages(path: Path) -> dict[str, Message]:
    """The viewer's English message table (ui_en.json at path): Korean UI string -> English.

    The Korean strings in the HTML template stay the source; in English mode the viewer swaps every
    UI string it finds in this table (text, tooltips, aria labels, toasts). pins.md and the API are
    not translated — they are a language-stable contract for agents. The one other kind of key is
    `reason:<code>`: the English the viewer shows for an API error body with that reason (errText).
    A missing or unreadable file gives an empty table; an entry that is neither a non-empty string nor
    well-formed plural forms is dropped."""
    try:
        table = _loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not is_object(table):
        return {}
    found = {key: ui_message(value) for key, value in table.items() if key}
    return {key: message for key, message in found.items() if message is not None}


def ui_message(value: object) -> Message | None:
    """The table value a page can show: a string that is not empty, or the plural forms {"one": ..., "other": ...} of a
    template key with {n}, "other" always there and no form empty. None for anything else."""
    if is_text(value):
        return value or None
    if not is_object(value):
        return None
    forms = {name: text for name, text in value.items() if name in ("one", "other") and is_text(text) and text}
    return forms if "other" in forms and len(forms) == len(value) else None


# A comment of a stylesheet, or a token that may hold what looks like one: a string, or a url() with no quotes.
_CSS_COMMENT = re.compile(
    r"""(/\*.*?\*/)|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|url\([^"')]*\)""",
    re.S,
)
# A comment that must stay: a licence notice, as the script's build reads one (tools/strip_comments.mjs).
_NOTICE = re.compile(r"/\*!|.*@(?:licen[sc]e|preserve|copyright)\b", re.S)


def without_css_comments(css: str) -> str:
    """The stylesheet without its comments but the licence notices: they are for the reader of the source, and the page is
    sent whole at every load. A line of nothing but a comment goes with it; between two characters that are no white
    space an empty comment is left, which parts them as the one before did. Strings and url() keep what they hold."""
    kept: list[str] = []
    at = 0
    for found in _CSS_COMMENT.finditer(css):
        comment = found[1]
        if comment is None or _NOTICE.match(comment):
            continue
        start, end = found.span()
        before = css[at:start]
        line = before[before.rfind("\n") + 1 :]
        line_end = css.find("\n", end)
        ends_line = line_end >= 0 and not css[end:line_end].strip()
        opens_line = not line.strip() and (len(line) < len(before) or css[at - 1 : at] in ("", "\n"))
        if ends_line and opens_line:
            before, end = before[: len(before) - len(line)], line_end + 1
        elif ends_line:
            before, end = before.rstrip(" \t"), line_end
        elif not css[start - 1 : start].isspace() and not css[end : end + 1].isspace() and start > 0 and end < len(css):
            before += "/**/"
        kept.append(before)
        at = end
    return "".join(kept) + css[at:]


def load_viewer_html(directory: Path) -> str:
    """Inline the stylesheets in cascade order, without their comments (without_css_comments). The page loads its classic
    script from the same origin."""
    page = (directory / "index.html").read_text(encoding="utf-8")
    css = without_css_comments("".join((directory / name).read_text(encoding="utf-8") for name in STYLESHEETS))
    if page.count(CSS_MARKER) != 1 or "__APP_JS__" in page or any(m in css for m in (CSS_MARKER, "__APP_JS__")):
        raise ValueError("invalid viewer template marker in index.html or its stylesheets")
    return page.replace(CSS_MARKER, css)


def load_viewer_script(directory: Path) -> str:
    """The viewer's script before its placeholders are filled: directory/dist/viewer.js, the one classic script
    tools/build_viewer.mjs builds from js/main.ts and its imports (docs/adr/0042-viewer-es-modules.md).
    The built file is committed, so serving needs no build step and no Node. A missing file or a marker in it is a
    packaging defect and raises (OSError / ValueError)."""
    text = (directory / VIEWER_SCRIPT).read_text(encoding="utf-8")
    if any(m in text for m in (CSS_MARKER, "__APP_JS__")):
        raise ValueError("a viewer template marker must not appear in the script")
    return text


def viewer_script(
    directory: Path,
    messages: Mapping[str, Message],
    *,
    pdfjs_version: str,
    katex_version: str,
    icons: Mapping[str, str],
) -> str:
    """The script GET /viewer.js serves (load_viewer_script) with its placeholders filled: the PDF.js and KaTeX versions,
    the icon table and the message table, in that order, and every {{ic:<name>}} token becomes its icon's <svg>, as in the
    page. The JSON forms are sorted by key so the script does not depend on the tables' order, and the message table's
    "</" is escaped ("<\\/", which a JS string reads back the same) as it was when the script sat inside the page. Raises
    like load_viewer_script, and KeyError for an icon token the table lacks."""
    script = load_viewer_script(directory)
    script = script.replace("__PDFJS_VERSION__", pdfjs_version)
    script = script.replace("__KATEX_VERSION__", katex_version)
    script = script.replace("__LUCIDE_JSON__", json.dumps(dict(icons), sort_keys=True))
    table = json.dumps(dict(messages), ensure_ascii=False, sort_keys=True).replace("</", "<\\/")
    script = script.replace("__UI_EN_JSON__", table)
    return ICON_TOKEN_RE.sub(lambda m: icon_svg(m.group(1), icons), script)


def script_key(script: str) -> str:
    """The content key of a filled script: the first 16 hex digits of the SHA-256 of its UTF-8 bytes. The page loads the
    script as /viewer.js?v=<key>, so a new script is a new URL for the browser's and the service worker's copies, and a
    page kept for offline reading is kept with the script it was served with."""
    return hashlib.sha256(script.encode("utf-8")).hexdigest()[:16]


def service_worker(directory: Path) -> str:
    """The service worker script GET /sw.js serves: directory/sw.js as it is, no placeholders.

    It shows the viewer's browser notifications (showNotification - Chrome on Android blocks the page's own new
    Notification()) and, on a click, brings the viewer tab forward and opens that pin - or, for the [되살리기] action
    on a 'dropped' notification, asks the tab to restore it; with no tab open, the new window's link carries
    &act=restore. It also keeps the copies a tab opens from with no network (docs/handbook/viewer.md
    §끊긴 채 보기와 핀 쌓기). A missing file is a packaging defect and raises OSError, like the page's parts."""
    return (directory / SERVICE_WORKER).read_text(encoding="utf-8")


def md_worker(directory: Path, markdown_it_version: str) -> str:
    """The Markdown parse worker GET /md-parse.mjs serves: directory/md-parse.mjs with __MARKDOWN_IT_VERSION__ filled, the
    ?v= of the vendored markdown-it it imports. A module worker the viewer starts from this origin when a Markdown
    document opens (markdown/view.ts); it parses within the limits it is sent and answers plain tokens, and touches no DOM.
    A missing file is a packaging defect and raises OSError, like the page's parts."""
    return (directory / MD_WORKER).read_text(encoding="utf-8").replace("__MARKDOWN_IT_VERSION__", markdown_it_version)


def viewer_html(
    directory: Path,
    *,
    pdfjs_version: str,
    katex_version: str,
    pretendard_version: str,
    marks: Mapping[str, str],
    icon_key: str,
    icons: Mapping[str, str],
    version: str,
    script_key: str,
) -> str:
    """The viewer page served at GET /, before the run-time placeholders: run_page() fills those per instance.

    The page and its stylesheet parts come from directory (load_viewer_html); the script's content key (script_key, of
    viewer_script's answer), pdfjs_version, katex_version, pretendard_version, the logo's inline SVGs (marks: placeholder
    -> markup, limn.viewer.mark.Brand.marks, in placeholder order), Limn's version and the favicon links' icon_key fill
    their placeholders, in that order, and every {{ic:<name>}} token becomes its icon's <svg> (icons is the table).
    The message table is not in the page: the script carries it (viewer_script). Raises like load_viewer_html, and KeyError for an icon token the table lacks.
    """
    page = load_viewer_html(directory)
    page = page.replace("__VIEWER_JS_KEY__", script_key)
    page = page.replace("__PDFJS_VERSION__", pdfjs_version)
    page = page.replace("__KATEX_VERSION__", katex_version)
    page = page.replace("__PRETENDARD_VERSION__", pretendard_version)
    for placeholder in sorted(marks):
        page = page.replace(placeholder, marks[placeholder])
    page = page.replace("__LIMN_VERSION__", html.escape(version, quote=True))
    page = page.replace("__ICON_KEY__", icon_key)
    return ICON_TOKEN_RE.sub(lambda m: icon_svg(m.group(1), icons), page)


# ---------------------------------------------------------------- what one run serves


@dataclass(frozen=True)
class ViewerFiles:
    """The viewer package as read from disk once per process: the page template (viewer_html, the run-time
    placeholders still in it), the service worker (service_worker), the ko -> en message table (load_ui_messages),
    the icon each favicon route serves (limn.viewer.mark.Brand.icons, by GET path; empty serves none), the Markdown
    parse worker (md_worker; empty serves none) and the page's script (viewer_script; empty serves none). The composition
    root reads it at startup (server.read_viewer), never at import."""

    template: str
    service_worker: str
    messages: dict[str, Message]
    icons: Mapping[str, Icon] = field(default_factory=dict[str, Icon])
    md_worker: str = ""
    script: str = ""


@dataclass(frozen=True)
class ServedViewer:
    """What the viewer routes of one run answer: the page GET / serves (the template with the run's interface language,
    label and accent, run_page), the service worker GET /sw.js serves, the message table a refused browser's page reads and the icon
    each favicon route serves (by GET path; the same for every run - the tile is never the instance colour) and the
    Markdown parse worker GET /md-parse.mjs serves (empty: none, 404) and the script GET /viewer.js serves (empty: none,
    404) - the same for every run - and the base path the run is reached under (run_page), for the one script a route
    writes itself (page_again_answer)."""

    page: str
    service_worker: str
    messages: dict[str, Message]
    icons: Mapping[str, Icon] = field(default_factory=dict[str, Icon])
    md_worker: str = ""
    script: str = ""
    base: str = ""


# A part of the page only a viewer with a base path has, and one only a viewer without has (index.html marks them).
WITH_BASE = re.compile(r"<!--with-base-->(.*?)<!--/with-base-->", re.DOTALL)
WITHOUT_BASE = re.compile(r"<!--without-base-->(.*?)<!--/without-base-->", re.DOTALL)
# An address in the page's own markup that starts at this server's root: a file (/viewer.js). The root itself ("/", the
# list of papers the back link opens) is no file of this server's.
ROOT_FILE = re.compile(r'(\s(?:href|src)=")(?=/\w)')


def at_base(page: str, base: str) -> str:
    """page (index.html, its parts still marked) for a viewer reached under base: the parts of the other kind of viewer
    gone and the marks with them. With a base, <html> names it (data-base, which platform/base.ts reads) and every file
    the markup loads is asked for below it."""
    if not base:
        return WITHOUT_BASE.sub(r"\1", WITH_BASE.sub("", page))
    page = WITH_BASE.sub(r"\1", WITHOUT_BASE.sub("", page))
    return ROOT_FILE.sub(r"\g<1>" + base, page).replace("<html ", '<html data-base="%s" ' % base, 1)


def run_page(template: str, label: str, accent: str, ui_lang: str | None, base: str = "") -> str:
    """The page GET / serves: template (viewer_html) with the run-time placeholders filled in - __UI_LANG__ with the
    instance's interface language (ko or en, --ui-lang; the empty string without it, and the head script then skips
    that step), then __LABEL__ with the HTML-escaped label, then __ACCENT__ with the accent (#rrggbb, startup.run_accent
    checks it), for the instance colour (--brand: the stripe, [더보기]'s label dot). The favicons do not depend on the run: tabs of different instances
    are told apart by their title. base is the path the browser reaches this run under when a front server takes it off
    the requests ("/p/<id>", no slash at its end), or "" for a run at its origin's root (at_base)."""
    out = at_base(template, base).replace("__UI_LANG__", ui_lang or "")
    out = out.replace("__LABEL__", html.escape(label, quote=True))
    return out.replace("__ACCENT__", accent)


def serve_viewer(files: ViewerFiles, label: str, accent: str, ui_lang: str | None, base: str = "") -> ServedViewer:
    """What a run labelled `label` in `accent` with interface language ui_lang (None = the browser's), reached under base
    ("" = the root), serves from the viewer files: the filled page (run_page), the Markdown parse worker, whose one
    import is asked for below base too, and the service worker, the message table, the icons and the script as read."""
    return ServedViewer(
        run_page(files.template, label, accent, ui_lang, base),
        files.service_worker,
        files.messages,
        files.icons,
        files.md_worker.replace("from '/vendor/", "from '%s/vendor/" % base),
        files.script,
        base,
    )
