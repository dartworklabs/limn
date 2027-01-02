"""GET paths and replies for the viewer shell and bundled browser assets."""

import functools
import hashlib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from limn.viewer.assemble import ServedViewer, VendorLibrary, script_key
from limn.viewer.mark import ICON_ROUTES
from limn.viewer.page_again_answer import page_again
from limn.web.csp import page_policy
from limn.web.errors import HTTPError
from limn.web.parse import query_first
from limn.web.reply import Reply, json_reply
from limn.web.routes import GetRequest

MERMAID_WORKER = "/vendor/mermaid/worker.mjs"


@dataclass(frozen=True)
class VendorServing:
    """How GET /vendor/<library>/<file> answers one bundled library: the media type of each file suffix it serves - the
    leaf-name validator (app.vendor_file) admits no other suffix - and the Cache-Control of a 200."""

    media: Mapping[str, str]
    cache: str


# PDF.js caches for a day: --pdfjs-dir can put other files under the same ?v=. markdown-it comes only from the package
# and the parse worker imports it with its version (?v=), but the worker itself is served no-cache, so a day bounds a
# stale copy the same way. KaTeX and Pretendard come only from the package, and every URL the page and their stylesheets
# name carries their version (?v=), so a copy never needs revalidating (docs/handbook/api.md §화면·PDF·정적 파일).
VENDOR: Mapping[VendorLibrary, VendorServing] = {
    "pdfjs": VendorServing({".mjs": "text/javascript; charset=utf-8"}, "public, max-age=86400"),
    "markdown-it": VendorServing({".mjs": "text/javascript; charset=utf-8"}, "public, max-age=86400"),
    "mermaid": VendorServing({".mjs": "text/javascript; charset=utf-8"}, "no-cache"),
    "katex": VendorServing(
        {".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".woff2": "font/woff2"},
        "public, max-age=31536000, immutable",
    ),
    "pretendard": VendorServing(
        {".woff2": "font/woff2", ".css": "text/css; charset=utf-8"}, "public, max-age=31536000, immutable"
    ),
}


class ViewerShellApp(Protocol):
    """Run-specific values needed to serve the viewer shell."""

    @property
    def APP_NAME(self) -> str:
        """The application's name as GET /api/version answers it; read, never set."""
        ...

    def viewer(self) -> ServedViewer:
        """Return the page, service worker and icons (by GET path) bound to this run."""
        ...

    def app_version(self) -> str:
        """Return the installed application version."""
        ...

    def vendor_file(self, library: VendorLibrary, name: str, suffixes: Collection[str]) -> Path | None:
        """Validate and locate one file of a bundled library: one leaf name ending in one of suffixes, or None."""
        ...

    def hdr_text(self, value: object, /) -> str:
        """Render a path safely for an HTTP refusal. The value is passed by position."""
        ...


@functools.lru_cache(maxsize=8)
def _page_policy(page: str) -> str:
    """The Content-Security-Policy of the viewer page GET / sends, from that very text (limn.web.csp.page_policy): the
    run fills a script (the interface language) and the stylesheet (the accent), so the hashes are the run's, never the
    template's. A run serves one page object, whose hash Python keeps, so after the first request this is a lookup."""
    return page_policy(page)


@functools.lru_cache(maxsize=8)
def _script_key(script: str) -> str:
    """The content key of the script this run serves (assemble.script_key), hashed once: a run serves one script object,
    whose hash Python keeps."""
    return script_key(script)


def _text_file(body: bytes, media: str, cache: str) -> Reply:
    """One of the viewer's own text files - a script, a module or a stylesheet: compressed for a browser that takes it,
    and tagged with its content, so a browser that still holds it gets a 304 instead of the file. The tag is weak: it
    names the text, which reaches a client packed or plain."""
    return Reply(200, body, media, cache, etag='W/"%s"' % hashlib.sha256(body).hexdigest()[:16], compress=True)


def _read(path: Path) -> bytes | None:
    """Read a served file or return None when it is unavailable."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _vendor(app: ViewerShellApp, library: VendorLibrary, path: str, name: str) -> Reply:
    """The bundled file `name` of library as its bytes, media type and cache (VENDOR), a text file as _text_file sends
    it and a font, which is packed already, as it is; a 404 not_found for any name the validator refuses - a subpath,
    traversal, an encoded character, a suffix the library does not serve - or a file that cannot be read."""
    served = VENDOR[library]
    vf = app.vendor_file(library, name, served.media.keys())
    data = None if vf is None else _read(vf)
    if vf is not None and data is not None:
        media = served.media[vf.suffix]
        return (
            _text_file(data, media, served.cache)
            if media.startswith("text/")
            else Reply(200, data, media, served.cache)
        )
    raise HTTPError(404, "없는 vendor 파일입니다: %s" % app.hdr_text(path)[:100], reason="not_found")


def get(request: GetRequest, app: ViewerShellApp) -> Reply | None:
    """Serve the viewer shell, its script, icons, version, service worker, Markdown parse worker, or a bundled PDF.js,
    markdown-it, Mermaid, KaTeX or Pretendard file (_vendor); None for a path that is not one of them.

    GET /viewer.js answers the page's script (assemble.viewer_script), revalidated on every load: a browser that holds
    this very script is told so (_text_file) and does not download it again. The page names it with its content key
    (?v=), so a page kept for offline reading finds the script it was served with. A page that names another key came
    from another version, before the server was replaced: it gets a script that loads the page again (page_again_answer).

    An ICON_ROUTES path answers the run's vendored icon file unchanged, publicly cacheable for a day. The page's links
    carry a content key (?v=), so a new drawing gets a new URL there; only those linked URLs are busted - the bare
    /favicon.ico and /apple-touch-icon.png a browser or iOS asks for on its own can stay cached for up to a day. A run
    whose viewer holds no icon for the path answers 404."""
    path = request.path
    if path == "/":
        page = app.viewer().page
        return Reply(200, page.encode(), "text/html; charset=utf-8", csp=_page_policy(page), compress=True)
    if path in ICON_ROUTES:
        icon = app.viewer().icons.get(path)
        if icon is None:
            raise HTTPError(404, "없는 아이콘입니다: %s" % app.hdr_text(path)[:100], reason="not_found")
        return Reply(200, icon.body, icon.content_type, "public, max-age=86400")
    if path == "/api/version":
        return json_reply({"name": app.APP_NAME, "version": app.app_version()})
    if path == "/sw.js":
        return _text_file(app.viewer().service_worker.encode(), "text/javascript; charset=utf-8", "no-cache")
    if path == "/viewer.js":
        script = app.viewer().script
        if not script:
            raise HTTPError(404, "없는 경로입니다: %s" % path, reason="not_found")
        if query_first(request.query, "v", _script_key(script)) != _script_key(script):
            return page_again(app.viewer().base)
        return _text_file(script.encode(), "text/javascript; charset=utf-8", "no-cache")
    if path == "/md-parse.mjs":
        worker = app.viewer().md_worker
        if not worker:
            raise HTTPError(404, "없는 경로입니다: %s" % path, reason="not_found")
        return _text_file(worker.encode(), "text/javascript; charset=utf-8", "no-cache")
    if path == MERMAID_WORKER:
        return _vendor(app, "mermaid", path, "worker.mjs")
    if path.startswith("/vendor/pdfjs/"):
        return _vendor(app, "pdfjs", path, path[len("/vendor/pdfjs/") :])
    if path.startswith("/vendor/markdown-it/"):
        return _vendor(app, "markdown-it", path, path[len("/vendor/markdown-it/") :])
    if path.startswith("/vendor/katex/"):
        return _vendor(app, "katex", path, path[len("/vendor/katex/") :])
    if path.startswith("/vendor/pretendard/"):
        return _vendor(app, "pretendard", path, path[len("/vendor/pretendard/") :])
    return None
