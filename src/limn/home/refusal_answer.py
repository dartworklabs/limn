"""How a home says no: the status of each reason, and the page a browser gets in place of JSON."""

import html
from collections.abc import Mapping

from limn.home.contracts import CannotDo
from limn.web.errors import HTTPError, Messages, ui_text

CONFLICT = 409
STATUS: Mapping[str, int] = {
    "not_found": 404,
    "no_such_paper": 404,
    "no_such_link": 404,
    "repository_not_found": 404,
    "main_not_found": 404,
    "no_such_branch": 404,
    "not_allowed": 403,
    "has_pins": 403,
    "folder_not_allowed": 403,
    "bad_code": 403,
    "bad_field": 400,
    "bad_request": 400,
    "too_many_codes": 429,
    "too_many_tries": 429,
    "disk_full": 507,
    "github_unreachable": 502,
    "starting": 503,
    "crashed": 503,
    "cannot_start": 503,
}

NOBODY = (
    "신원을 확인할 수 없는 요청입니다",
    "로그인한 장치에서 이 서버의 주소로 여세요. 서버 컴퓨터에서는 열리지 않을 수 있습니다.",
)
# A reason's heading and what to do about it. {login} is filled from the refusal.
PAGES: Mapping[str, tuple[str, str]] = {
    "not_member": ("이 서버의 명단에 없습니다: {login}", "이 서버의 소유자에게 추가해 달라고 하세요."),
    "unauthenticated": NOBODY,
    "headerless": NOBODY,
    "loopback_agent_off": NOBODY,
    "access_unreadable": (
        "들어올 수 있는 사람을 확인하지 못했습니다",
        "이 서버의 관리자에게 알리세요. 그동안 아무도 들어올 수 없습니다.",
    ),
    "starting": ("논문을 준비하고 있습니다", "잠시 뒤 저절로 다시 엽니다."),
    "crashed": ("이 논문을 지금 열 수 없습니다", "논문 목록에서 다시 시작할 수 있습니다."),
    "cannot_start": ("이 논문을 지금 열 수 없습니다", "논문 목록에서 다시 시작할 수 있습니다."),
    "no_such_paper": ("없는 논문입니다", "목록에서 빠졌거나, 볼 수 있는 권한이 없거나, 주소가 잘못되었습니다."),
}
AGAIN = 3  # seconds until a page of a paper that is starting looks again, and the Retry-After of every 503


def refusal_of(why: CannotDo) -> HTTPError:
    """The response to what could not be done."""
    return HTTPError(STATUS.get(why.reason, CONFLICT), why.words, reason=why.reason)


def _link(url: str, words: str) -> str:
    """A link of the page."""
    return '<a href="%s">%s</a>' % (html.escape(url), html.escape(words))


def refusal_page(e: HTTPError, lang: str, messages: Messages) -> str:
    """The page for a browser that opened the list or a paper and was refused. It asks again by itself while the paper
    is starting; a saved language is not known here, so a link opens the page in the other one."""
    _kind, params = e.page or ("", {})
    texts = PAGES.get(e.reason, ("열 수 없습니다 ({code})", ""))
    head, hint = (ui_text(words, lang, messages, **{**params, "code": e.code}) for words in texts)
    detail = str(e.body.get("error") or "") if e.reason in ("crashed", "cannot_start") or e.reason not in PAGES else ""
    other = "en" if lang == "ko" else "ko"
    links = [] if e.code in (401, 403) else [_link("/", ui_text("논문 목록", lang, messages))]
    links.append(_link("?lang=" + other, "English" if other == "en" else "한국어"))
    return (
        '<!doctype html><html lang="%s"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Limn · %s</title>%s'
        '<style>body{font:15px/1.6 "Pretendard","Noto Sans KR",system-ui,sans-serif;max-width:36rem;margin:15vh auto;'
        "padding:0 1.25rem;color:#18181b;background:#fafafa}h1{font-size:1.15rem;margin:0 0 .6rem}"
        "p{margin:.4rem 0;color:#3f3f46}.d{font:13px ui-monospace,monospace;word-break:break-all}a{color:#1860cf}"
        "@media(prefers-color-scheme:dark){body{color:#fafafa;background:#09090b}p{color:#a1a1aa}a{color:#6ea8fe}}"
        "</style></head><body><h1>%s</h1>%s%s<p>%s</p></body></html>"
    ) % (
        lang,
        e.code,
        '<meta http-equiv="refresh" content="%d">' % AGAIN if e.reason == "starting" else "",
        html.escape(head),
        "<p>%s</p>" % html.escape(hint) if hint else "",
        '<p class="d">%s</p>' % html.escape(detail) if detail else "",
        " · ".join(links),
    )
