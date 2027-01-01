"""What the HTTP layer refuses with, and how a refusal reads: the error type, the refusal tables and the browser page.

HTTPError is the one exception the handler turns into an error response ({"error": <Korean message>, "reason":
<code>, ...extra}); the messages and reason codes are part of the agent contract (docs/handbook/api.md §오류 응답) and
the messages are never reworded - the viewer shows English by the reason (ui_en.json `reason:<code>`). InputRejected is the value a
boundary parser returns instead of raising. The tables below give pin-scoping refusals (limn.revisions.scope) their texts.
Pick refusals live with the location feature; comparison worker failures live with the revision feature.
BUILD_FAILURES gives a failed document build (limn.builds.values.FailedBuild) the text its log opens with;
build_failure_log() is handed to the build the same way.

A browser that opens the viewer (GET / asking for HTML) and is refused gets a short readable page instead of raw
JSON (v0.2.1), in the viewer's language (ko/en) from the same message table the viewer uses (ui_en.json).
"""

import html
from collections.abc import Mapping
from email.message import Message
from typing import NamedTuple, TypeAlias

# A page-kind error's (kind, params): kind is a key of ERROR_PAGE_TEXT, params fill its {placeholders}.
PageRef: TypeAlias = tuple[str, dict[str, object]]
# The viewer's ko -> en message table (ui_en.json): a string, or plural forms of which the page uses "other".
Messages: TypeAlias = Mapping[str, str | dict[str, str]]


class HTTPError(Exception):
    """The handler turns this directly into a JSON error response: status `code`, body
    {"error": msg, "reason": reason, **extra}.

    msg is the Korean text agents already read (api.md §오류 응답 - never reworded); reason is the stable snake_case
    code for the same refusal, required so that no refusal goes out without one. The viewer shows English by the
    reason (ui_en.json `reason:<code>`), agents may branch on it. page names the readable HTML page a browser gets
    instead when it opens the viewer (error_page_html); without it the browser gets the generic page with msg as its
    detail line.
    """

    def __init__(self, code: int, msg: str, *, reason: str, page: PageRef | None = None, **extra: object) -> None:
        """Keep the status, the reason, the JSON body (error, reason, then extra in order) and the optional page reference."""
        super().__init__(msg)
        self.code: int = code
        self.reason: str = reason
        self.body: dict[str, object] = dict({"error": msg, "reason": reason}, **extra)
        self.page: PageRef | None = page


class InputRejected(NamedTuple):
    """A request field the server refuses with 400; message is the response's error text, word for word, and reason
    its stable code (api.md §오류 응답), which the HTTP answer puts next to it.

    Boundary parsers (server.py's parse_* functions) return it instead of raising; the handler answers it with
    HTTPError(400, message, reason=reason). A NamedTuple, as it was when it lived in server.py, so values compare
    exactly as before."""

    message: str
    reason: str


# Expected refusals of pin scoping (limn.revisions.scope.ScopeRefusal, one type each) -> (status, message, API reason). The one
# place they become responses - the revision answers for requests (features.revisions.answer.revision_answer), and through
# the comparison feature the status a failed build stores. The messages and reasons are part of the agent
# contract (api.md §핀 단위 변경 보기); tests pin every body and check that every refusal type has its row.


# Why a document's build failed (limn.builds.values.FailedBuild's kind) -> the text that opens its log; {detail} is the
# failure's detail (the copy error, the unwritable PDF copy's OSError, the missing PDF's path, the exception's repr).
# The log carries it into POST /api/rebuild's answer, GET /api/build's log_tail, builds.json's last.log_tail and the
# startup refusal (docs/handbook/build-sync.md §빌드 결과). tests check that every kind has its row.


# The page kinds identity refusals name (HTTPError page=(kind, params)) -> (heading, hint). The Korean text is the key
# into the viewer's message table (ui_en.json), so the page follows the same ko/en table as the viewer.
ERROR_PAGE_TEXT = {
    "not-member": (
        "이 뷰어의 멤버가 아닙니다: {login}",
        "이 뷰어의 소유자에게 멤버로 추가해 달라고 요청하세요: limn member add <인스턴스> {login}",
    ),
    "not-allowed": (
        "이 뷰어에 허용되지 않은 계정입니다: {login}",
        "이 뷰어의 소유자에게 --allow 목록에 넣어 달라고 요청하세요",
    ),
    "no-identity": (
        "신원을 확인할 수 없는 요청입니다",
        "사람 계정으로 로그인한 장치에서 여세요. 에이전트는 토큰(Authorization: Bearer)을 씁니다: limn token create <인스턴스>",
    ),
}


def page_lang(headers: Message, query: Mapping[str, list[str]], default: str | None) -> str:
    """ko or en for a server-rendered page, in the viewer's order: ?lang=, else the instance's default (--ui-lang; None
    when not given), else the first Accept-Language tag (ko* -> ko, anything else en). The viewer's saved choice is
    the browser's and reaches the page through REOPEN_SCRIPT."""
    v = (query.get("lang") or [""])[0]
    if v in ("ko", "en"):
        return v
    if default in ("ko", "en"):
        return default
    first = (headers.get("Accept-Language") or "").split(",")[0].strip().lower()
    return "ko" if first.startswith("ko") else "en"


# The refused page's one fixed line (no user data): the server cannot see this device's saved choice (localStorage
# limnLang), so without ?lang= a saved ko or en other than the page's language (the first %s) reopens /?lang=<it> below
# the run's base path (the second) - that request has ?lang=, so it stops there.
REOPEN_SCRIPT = (
    "<script>try{var s=localStorage.getItem('limnLang');"
    "if(!/[?&]lang=/.test(location.search)&&(s==='ko'||s==='en')&&s!=='%s')location.replace('%s/?lang='+s);}"
    "catch(e){}</script>"
)


def ui_text(key: str, lang: str, messages: Messages, **params: object) -> str:
    """One message from the viewer's table, filled in (the server-side twin of the viewer's translateTemplate()).

    In ko the Korean key is the text; in en it is the table's entry (its "other" form when plural), or the key
    itself when the table has none. Each {name} placeholder is replaced by str(params[name]).
    """
    v = messages.get(key, key) if lang == "en" else key
    if isinstance(v, dict):
        v = v.get("other", key)
    for k, x in params.items():
        v = v.replace("{%s}" % k, str(x))
    return v


def error_page_html(e: HTTPError, lang: str, messages: Messages, base: str = "") -> str:
    """The readable page for a browser whose GET / was refused: e's page kind (heading and hint) when it names one,
    else a generic heading with the error text as a detail line; every value is HTML-escaped. The page links to
    itself in the other language (/?lang=) and carries REOPEN_SCRIPT for lang, so a language saved on the device
    wins as it does in the viewer. base is the path the browser reaches this run under ("" = the root)."""
    kind, params = e.page or ("", {})
    if kind in ERROR_PAGE_TEXT:
        head, hint = (ui_text(k, lang, messages, **params) for k in ERROR_PAGE_TEXT[kind])
        detail = ""
    else:
        head, hint = ui_text("이 뷰어를 열 수 없습니다 ({code})", lang, messages, code=e.code), ""
        detail = str(e.body.get("error") or "")
    other = "en" if lang == "ko" else "ko"
    esc = html.escape
    return (
        '<!doctype html><html lang="%s"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Limn · %s</title>%s'
        '<style>body{font:15px/1.6 -apple-system,BlinkMacSystemFont,"Pretendard","Noto Sans KR",sans-serif;max-width:36rem;'
        "margin:15vh auto;padding:0 1.25rem;color:#18181b;background:#fafafa}h1{font-size:1.15rem;margin:0 0 .6rem}"
        "p{margin:.4rem 0;color:#3f3f46}code,.d{font:13px ui-monospace,monospace;word-break:break-all}"
        "a{color:#1860cf}@media(prefers-color-scheme:dark){body{color:#fafafa;background:#09090b}p{color:#a1a1aa}a{color:#6ea8fe}}"
        '</style></head><body><h1>%s</h1>%s%s<p><a href="%s/?lang=%s">%s</a></p></body></html>'
        % (
            lang,
            esc(str(e.code)),
            REOPEN_SCRIPT % (lang, base),
            esc(head),
            "<p>%s</p>" % esc(hint) if hint else "",
            '<p class="d">%s</p>' % esc(detail) if detail else "",
            base,
            other,
            "English" if other == "en" else "한국어",
        )
    )
