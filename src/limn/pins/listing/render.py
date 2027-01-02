"""pins.md rendering: the agents' work list as text, from one explicit input.

pins.md is an agent contract (docs/handbook/api.md §pins.md): its columns, markers and Korean header lines are read
by agents in other repositories, so the bytes this module produces must only ever grow. Everything here is pure.
What the text needs from outside the records - the run settings, the documents and their build stamps, the clock,
this machine's token file, and what other parts decide about each pin (where its file is, its overlap badge, who it
is addressed to, its current thread round) - arrives as values in PinsMdInput, built by the pin listing feature.
"""

import math
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from limn.pins.element import (
    EL_FILE_MAX as MAP_MAX_PATH,
    EL_LINE_MAX as MAP_MAX_LINE,
    element_of,
)
from limn.pins.location.overlaps import PinOverlap
from limn.pins.model import OpenPin, Record, ReviewPin, ThreadEntry, is_frac, is_object, is_region_pin, state_of
from limn.pins.pairing.model import LagRow, LagSection, PairLine, PairsMd, PinPlace, Place
from limn.pins.suggestion import SuggestState, hidden_added, suggestion_of
from limn.pins.thread import claim_holds
from limn.pins.verdict import verdict_of, whole_page_target
from limn.platform.text import flat, is_canonical_path, truncate_quote
from limn.platform.values import is_finite_num, is_int
from limn.security.guidance import token_file_curl
from limn.security.values import PERSON_SOURCES, IdentitySource, Role

# How much of a line pin's quote pins.md shows: a search hint, not the text. A pin keeps up to 160 characters for the
# viewer (limn.pins.editing.values.PDF_QUOTE_MAX); pins.md quotes 60 of them, as it always has.
PINS_MD_QUOTE_MAX = 60


@dataclass(frozen=True)
class DocHeading:
    """One configured document as pins.md names it, with its build stamp as read from its build folder.

    view_only: its pins are page regions - the header says ", 보기 전용" and its section title "— 보기 전용 PDF(줄 번호
    없음)". builds_from_source: its stamp reads "빌드" (latexmk built the pages); otherwise "그림" (the pages were
    rendered from a file Limn only reads). head is the short git hash the page images came from ('-' outside git) and
    built_at when they were committed; either is None when the document was never built. path is the main file
    relative to --manuscript. has_element_map: a figure document (Doc.has_element_map) - its section title says
    '— 그림(요소 지도)': its pins are lines of the drawing code, re-rendered in the figure repository and never rebuilt.
    renders_in_browser: a document the browser draws from its source (Doc.renders_in_browser) - its section title says
    '— Markdown(쪽 없음)', or '— 텍스트(쪽 없음)' when text_lines (a text document, ADR-0029): its pins have no page
    and nothing is built. numbers_paragraphs: a HWP or Word document - its section title says that the numbers are
    paragraph numbers, and the guidance line how it is read and edited."""

    key: str
    name: str
    path: str
    view_only: bool
    builds_from_source: bool
    head: str | None
    built_at: str | None
    has_element_map: bool = False
    renders_in_browser: bool = False
    text_lines: bool = False
    numbers_paragraphs: bool = False


@dataclass(frozen=True)
class PinFacts:
    """What the renderer knows about one open or awaiting-review pin beyond its record - facts other parts decide.

    doc_key: the document the pin belongs to (a legacy record without one belongs to the first document).
    location: a line pin's file as the location column shows it - relative to --manuscript when it can be placed
    there, else the stored file's name (or the record's name); empty for a view-only PDF's pin, which has no file.
    line_len: the length of the pin's one line when the pin is open, spans exactly one line, carries a quote and its
    file is placed under --manuscript; None otherwise - the long-line quote exception reads nothing else of the file.
    badge: the overlap badge ('#N 범위 안', ...) or "". reopened: reopened since its last close. addressed: logins it
    is handed to (the assignee, or a legacy question's @-tags). fyi: logins tagged for reference only. round: the
    thread posts of the current round, oldest first. el_sync: a figure pin's element on its document's current map
    ('ok' | 'moved' | 'lost'), None for another pin or when the map does not load. impl_scope: the folder of the pin's
    document relative to --manuscript ("" for the manuscript root), None when that document is not served - the
    renderer joins it with the element's stored shared-part file (shared_part_path) and decides what may be shown.
    suggest_state: an open pin's suggested edit measured against its lines now (projection.suggest_view:
    'ready' | 'changed' | 'unknown'), None for a pin without one. superseded_by: the number of the verdict pin that is
    this verdict pin's target's current verdict (limn.pins.verdict.superseded_by), None when it is not superseded or not
    a verdict pin."""

    doc_key: str
    location: str
    line_len: int | None
    badge: str
    reopened: bool
    addressed: tuple[str, ...]
    fyi: tuple[str, ...]
    round: tuple[ThreadEntry, ...]
    el_sync: str | None = None
    impl_scope: str | None = None
    suggest_state: SuggestState | None = None
    superseded_by: int | None = None


@dataclass(frozen=True)
class Requester:
    """Who the request reading pins.md is recorded as (GET /pins.md's requester line): the display name, the login pins
    record, the role and where the identity came from (limn.security.access.identity_source). The renderer's own input,
    filled at the edge from the request's principal by requester_of(); it grants nothing."""

    name: str
    login: str
    role: Role
    source: IdentitySource

    def is_person(self) -> bool:
        """Would a write through this request be recorded as a person (a tailnet or proxy header, the local owner)? True
        also for a person whose people.json role is agent; False for a token and the headerless loopback agent."""
        return self.source in PERSON_SOURCES


def requester_of(actor: Mapping[str, object], role: Role, source: IdentitySource) -> Requester:
    """The Requester of a request whose principal records actor ({login, name, ...}) with role, its identity having come
    from source. An actor without a name is named by its login; a missing login is empty. Total over any mapping."""
    login = str(actor.get("login") or "")
    return Requester(str(actor.get("name") or "") or login, login, role, source)


@dataclass(frozen=True)
class PinsMdInput:
    """Everything one rendering of pins.md reads.

    rows: every live pin record (open, awaiting review, done), as stored. facts: PinFacts of each row that is open or
    awaiting review, by the row's place in rows (two rows may hold one number). base: the base URL the guidance's
    curl examples use; None means loopback (the file written to disk), a different value is a remote reader
    (GET /pins.md through another host). port: the loopback port. root: the path this server is under ("" = its own
    address). manuscript, label, repo: the run's --manuscript,
    paper label and repository URL (None or "" = none).
    docs: the configured documents in order, never empty. people: @-tag candidates by login ({name, ...}).
    now: the epoch seconds claims are measured against. updated: the refresh time as the header shows it.
    token_file: the shell path of this machine's agent token file when it exists, else None. requester: who the
    request reading this text is (GET /pins.md); None for the file written to disk, which has no requester and says
    so (requester_line). pairs: what the translation pairs add (PairsMd), None when the instance declares none - then
    nothing of them is written."""

    rows: Sequence[Record]
    facts: Mapping[int, PinFacts]
    base: str | None
    port: int
    manuscript: str
    label: str
    repo: str | None
    docs: Sequence[DocHeading]
    people: Mapping[str, Record]
    now: float
    updated: str
    token_file: str | None
    requester: Requester | None = None
    root: str = ""
    pairs: PairsMd | None = None  # the translation pairs' head lines and pin places; None: no pair is declared


def ceil5(minutes: float) -> int:
    """Rounds minutes up to 5-minute steps (minimum 5). Same rule as the viewer's ceil5() - an estimate is approximate, so showing it to the minute would be false precision."""
    return max(5, int(math.ceil(minutes / 5.0 - 1e-9)) * 5)


def _text_in(stored: object, key: str) -> str:
    """The text a stored object holds under key - the name of a recorded actor, a pin's note; "" when it holds none, and for
    no object."""
    value = stored.get(key) if is_object(stored) else None
    return value if isinstance(value, str) else ""


def claim_md(r: Record, now: float) -> str:
    """The in-progress marker for pins.md's number column - "처리 중(이름, 약 15분)". The remaining estimate is rounded up to 5-minute
    steps, or "예상 초과" if exceeded; a legacy claim made without an estimate shows just the name, and so does one whose stored
    estimate is no finite time (a hand-edited Infinity, which the store keeps): one pin never fails the sheet. The lock auto-expiry
    time is never used (it was misread as the estimated completion time). now is epoch seconds."""
    name = md_cell(_text_in(r.get("claimed_by"), "name") or "?")
    eta = r.get("eta_ts")
    if not is_finite_num(eta):
        return "처리 중(%s)" % name
    left = (float(eta) - now) / 60.0
    return "처리 중(%s, %s)" % (name, "약 %d분" % ceil5(left) if left > 0 else "예상 초과")


# Every line end of str.splitlines(), CRLF first so that it is one.
_LINE_END = re.compile("\r\n|[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def md_cell(v: object, newline: str = " ") -> str:
    """One pins.md table cell. '|' would add a column and a line end would break the row - if a record value
    went in as-is, the table would break (observed: kind 'env:x|y' produced an 8-column row). Every line end
    str.splitlines() knows becomes newline, so a row is whole for a reader that splits that way too. Every cell goes
    through this function."""
    s = str("" if v is None else v).replace("|", "\\|")
    if s.isprintable():  # no line end is a printable character, and most cells hold nothing else
        return s
    return _LINE_END.sub(lambda _end: newline, s)


def region_text_of(r: Record) -> str:
    """A view-only pin's location text: "쪽 3, 영역 가로 12-55% 세로 30-48%". A frac that is not four finite numbers (a
    hand-edited NaN or Infinity is one the store keeps) reads as the zero box, so one such pin never fails the sheet."""
    frac = r.get("frac")
    try:
        x, y, w, h = [float(v) * 100 for v in frac] if is_frac(frac) else [0.0] * 4
    except OverflowError:
        x = y = w = h = 0.0
    if not all(math.isfinite(v) for v in (x, y, w, h, x + w, y + h)):
        x = y = w = h = 0.0
    return "쪽 %s, 영역 가로 %d–%d%% 세로 %d–%d%%" % (
        r.get("page", "?"),
        round(x),
        round(x + w),
        round(y),
        round(y + h),
    )


def page_col(r: Record) -> str:
    """The page column: the pin's page, or `—` for a line pin without one - a Markdown or text document's, which has no
    pages (docs/adr/0025-html-document-surface.md D2, docs/adr/0029-text-documents.md D1). A region pin always has its page."""
    return md_cell(r["page"]) if "page" in r else "—"


def location_col(r: Record, facts: PinFacts) -> str:
    """The location column: the file (facts.location - relative to --manuscript, so for a root file the basename, as
    before) and the line range. A view-only PDF's pin has no line, so it's "쪽 N, 영역 ..." instead (the PDF path is in
    the document section header)."""
    if is_region_pin(r):
        return md_cell(region_text_of(r))
    return "`%s L%s-L%s`" % (md_cell(facts.location), md_cell(r.get("lo")), md_cell(r.get("hi")))


def range_label(r: Record) -> str:
    """Range column: if scope is set, env* -> env:<name>, para -> paragraph, raw/lines -> lines, a Markdown document's
    block -> its kind md:<block> (or block when the kind is no md: one) and section -> md:section, a text document's
    indent -> indent (ADR-0029 D3); otherwise the legacy kind. Every branch that shows a record value escapes it through md_cell."""
    if is_region_pin(r):
        return "영역"
    scope = r.get("scope")
    if scope and str(scope).startswith("env"):
        k = str(r.get("kind") or "")
        return md_cell(k if k.startswith("env:") else "env:%s" % (k or "?"))
    if scope == "para":
        return "paragraph"
    if scope in ("raw", "lines"):
        return "lines"
    if scope == "block":
        k = str(r.get("kind") or "")
        return md_cell(k) if k.startswith("md:") else "block"
    if scope == "section":
        return "md:section"
    if scope == "indent":
        return "indent"
    return md_cell(r.get("kind") or "")


def render_quote(r: Record, facts: PinFacts) -> str:
    """The «quote...» exception: only when the pin range is a single line, that line exceeds 600 characters, and scope is raw/para/absent.
    Always attached for a view-only PDF's pin - with no line number, the region text is the agent's only clue to the source.
    The line's length is facts.line_len (None when the file is outside the tree - never read - or has no such line).
    A line pin's quote is cut to PINS_MD_QUOTE_MAX characters (with …); a region pin's is shown as stored."""
    if is_region_pin(r):
        q = r.get("quote")
        return "«%s» " % md_cell(q) if q else ""
    scope = r.get("scope")
    if scope not in (None, "raw", "para"):
        return ""
    lo, hi = r.get("lo"), r.get("hi")
    if not (is_int(lo) and is_int(hi)) or lo != hi:
        return ""
    q = r.get("quote")
    if not q:
        return ""
    if facts.line_len is None or facts.line_len <= 600:
        return ""
    # A quote saved before line pins kept 160 characters is at most 60 already, its ellipsis included, so cutting at
    # 60 leaves it as it was; a longer one is cut once, with a fresh ellipsis. Only the pipe character is escaped.
    return "«%s» " % md_cell(truncate_quote(q, PINS_MD_QUOTE_MAX))


def josa(n: object, cons: str, vowel: str) -> str:
    """Korean particle after a number - '#20과'/'#2와', '#20을'/'#2를'. Decided by the final sound of the Sino-Korean reading:
    ending in 0 (ship/baek/cheon/man/yeong) takes the consonant-final particle, and so do the digits 1/3/6/7/8
    (il/sam/yuk/chil/pal). Same rule as the viewer's josa()."""
    d = str(n)[-1:]
    return cons if d == "0" or d in "13678" else vowel


# The names of the units of 10,000 in Korean (만 억 조 경 해 자 양 구 간 정 재 극 ...) by how many times 10,000 they are: the
# ones that end in a consonant other than ㄹ, so a number whose last spoken unit is one takes '으로'.
_UNIT_ENDS_IN_CONSONANT = frozenset({1, 2, 4, 7, 9, 10, 12})  # 만 억 경 양 간 정 극; 조 해 자 구 재 ... end in a vowel


def josa_ro(n: int) -> str:
    """'로' or '으로' after number n read in Korean: decided by the last syllable spoken. That is the digit's name for
    a number that does not end in 0 (일 이 삼 사 오 육 칠 팔 구: '으로' after 삼 and 육 only, the rest end in a vowel or
    ㄹ), 십·백·천 for one that ends in 0 inside its last group of four digits (all end in a consonant other than ㄹ:
    '으로'), and the unit of the last non-empty group of four otherwise: 만, 억, 경 ... take '으로', 조, 해 ... '로'
    (10**12, 일조, takes '로'). Differs from the viewer's josaToward(), which reads the last digit only, for such a number;
    a pin number never gets there. 0 (영) takes '으로'."""
    unit = 0
    while n and n % 10_000 == 0:
        n //= 10_000
        unit += 1
    if unit:
        return "으로" if unit in _UNIT_ENDS_IN_CONSONANT else "로"
    return "으로" if n % 10 in (0, 3, 6) else "로"


def rel_badge(rel: Sequence[PinOverlap], by_id: Mapping[int, Record], me: Record | None = None) -> str:
    """Picks one representative relationship for pins.md / card tags, as a short label that says what to do.

    1. If there's a pin with the exact same range (the same spot marked twice), the one with the smallest id: '#N과 같은 범위'
    2. If there's an inside relationship, the smallest enclosing outer pin: '#N 범위 안'
    3. The smallest-id partial: '#N과 일부 겹침'
    contains (wraps) is never shown. Since the rel entries from GET /api/pins are only {id,rel} (the
    contract), ranges are looked up from by_id (the full rows). Without me (this pin), same-range pins
    can't be singled out, so only inside and partial are considered. The viewer's relBadge() is the same rule."""
    others = [(x["id"], x["rel"]) for x in rel]
    same = [pid for pid, _ in others if me is not None and _lines_of(by_id.get(pid)) == _lines_of(me)]
    if same:
        return "#%d%s 같은 범위" % (min(same), josa(min(same), "과", "와"))

    def span(pid: int) -> tuple[int, int]:
        """An enclosing pin's line span (a number not known, or now a pin's without lines, last), then its id - the
        smallest enclosing pin wins."""
        lo, hi = _lines_of(by_id.get(pid))
        return hi - lo if is_int(lo) and is_int(hi) else 1 << 30, pid

    insides = [pid for pid, how in others if how == "inside"]
    if insides:
        return "#%d 범위 안" % min(insides, key=span)
    partials = [pid for pid, how in others if how == "partial"]
    if partials:
        return "#%d%s 일부 겹침" % (min(partials), josa(min(partials), "과", "와"))
    return ""


def _lines_of(r: Record | None) -> tuple[object, object]:
    """The first and the last line a record names; None for each it does not."""
    return (None, None) if r is None else (r.get("lo"), r.get("hi"))


LEGEND = (
    "표시: '#N 범위 안'·'#N과 같은 범위' = N과 한 번에 고치고 둘 다 닫는다 · '#N과 일부 겹침' = 참고만, 각자 처리해도 된다 · "
    "'처리 중(이름, 약 N분)' = 다른 에이전트가 잡음, 건너뛴다 · '수정됨' = 저장 뒤 메모·범위가 바뀜 · "
    "'위치 잃음' = 위치를 되찾지 못함(네가 방금 고친 곳이면 확인 후 닫아도 된다) · "
    "'질문' = 고칠 곳이 아니라 물음이다, 답글(reply)로 답하고 닫는다 · "
    "'다시 열림' = 검토에서 되돌아온 핀, 메모 칸의 '다시 연 이유'대로 다시 고친다 · "
    "'→ @이름' = 담당이 사람인 핀(담당 없는 옛 핀은 사람에게 물은 질문 핀), 사용자가 따로 시키지 않으면 건너뛴다 · "
    "'참고 @이름' = 알림만 간 참고용 태그다, 담당이 아니므로 건너뛰지 않는다 · "
    "«…» = 줄 안에서 가리킨 부분의 렌더 글자(검색 힌트, 원문과 다를 수 있음)"
)
# pins.md's agent-auth header line (docs/handbook/api.md §인증). Agents match its start; token_guidance_line() only
# appends to it.
TOKEN_GUIDANCE = (
    '에이전트 인증: 모든 요청에 `Authorization: Bearer <토큰>` 헤더를 붙인다(`curl -H "Authorization: Bearer $LIMN_TOKEN" …`, '
    "토큰은 사용자가 `limn token create <인스턴스>` 로 발급해 준다) · "
    "헤더 없는 로컬 요청을 에이전트로 받는 방식은 폐지 예정이다 · "
    "테일넷 주소(원격)로 오는 신원 헤더 없는 요청(태그 장치 등)은 403 이다 — 원격 에이전트는 반드시 토큰을 붙인다"
)


def token_guidance_line(shown_file: str | None) -> str:
    """The agent-auth line of pins.md: TOKEN_GUIDANCE, plus one clause when this machine's agents have a token file to
    send (shown_file, its shell path; None = no file yet, or a remote reader who cannot reach it). The clause is
    appended after TOKEN_GUIDANCE, never woven in, so the line always starts with what agents match."""
    if not shown_file:
        return TOKEN_GUIDANCE
    return (
        TOKEN_GUIDANCE
        + " · 이 기기의 에이전트는 토큰 파일을 붙인다: "
        + token_file_curl(shown_file)
        + "(파일 내용은 출력하지도 저장소에 옮기지도 않는다)"
    )


REPLY_GUIDANCE = (
    "답글(0.2.2): 사람 신원으로 단 답글은 검토 대기·완료 핀을 다시 연다(답글이 다시 연 이유가 된다) — "
    "토큰 없이 사람 신원을 달고 가는 에이전트('요청자:' 줄의 신원 출처가 테일넷 헤더·프록시 헤더·로컬 소유자)는 "
    "그 사람이 내가 일하는 사용자일 때만 답글을 달고 "
    '본문에 `"reopen":false` 를 넣는다 · 토큰을 쓰는 에이전트의 답글은 상태를 바꾸지 않는다'
)


# The requester line, right after '갱신:' (docs/handbook/api.md §pins.md 요청자 줄): who GET /pins.md's request is
# recorded as, so an agent on a machine signed in as someone else stops before it writes. Agents match its start.
REQUESTER_SOURCES: dict[IdentitySource, str] = {
    "tailnet-header": "테일넷 헤더(이 기기에 로그인한 테일넷 계정)",
    "proxy-header": "프록시 헤더(인증 프록시가 보낸 사용자)",
    "local-owner": "로컬 소유자(--auth local 의 루프백 요청)",
    "token": "토큰",
    "loopback-agent": "헤더 없는 루프백(폐지 예정)",
}
REQUESTER_PERSON_TAIL = (
    " — 이 요청으로 쓰면 이 사람으로 기록된다 · 내가 일하는 사용자가 아니면 쓰지 말고 "
    "사용자에게 토큰을 요청한다(`limn token create <인스턴스>`)"
)
REQUESTER_AGENT_TAIL = " — 이 요청으로 쓰면 에이전트로 기록된다"
# The same line in the file on disk, which every reader on the machine shares: it names no one. %s = the loopback base.
REQUESTER_DISK = (
    "요청자: 없음(디스크 사본) — 쓰는 요청의 신원은 요청마다 정해진다 · "
    "확인하려면 쓸 때와 같은 인증으로 `curl -s %s/pins.md` 를 읽어 이 줄을 본다"
)


def one_line(text: str) -> str:
    """text with every line break Python's str.splitlines() knows (\\n, \\r, \\u2028, \\x1c, ...) turned into one space,
    so a value from an identity header can never start a new line of pins.md."""
    return " ".join(text.splitlines())


def literal_text(text: str) -> str:
    """text as Markdown shows it literally right before `(` and a code span: every backslash, backtick and square bracket
    backslash-escaped (CommonMark §backslash escapes), so a display name can neither open nor close the code span that
    follows it nor make `[name](...)` a link that swallows it."""
    return "".join("\\" + c if c in "\\`[]" else c for c in text)


def inline_code(text: str) -> str:
    """text as one Markdown code span that shows it verbatim: fenced by one backtick more than its longest backtick run,
    with a space inside the fence when text starts or ends with a backtick (CommonMark strips one such space)."""
    longest = max((m.end() - m.start() for m in re.finditer("`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return fence + pad + text + pad + fence


def requester_line(requester: Requester | None, loopback_base: str) -> str:
    """pins.md's requester line. None (the file on disk) gives REQUESTER_DISK, naming no one and pointing at
    loopback_base's GET /pins.md; a requester gives its name, login (in a code span), role and identity source, then
    REQUESTER_PERSON_TAIL for a person's identity - stop unless that person is the user you work for - or
    REQUESTER_AGENT_TAIL. The name and login are made one line first, so the line is always one line of the text,
    and the name's backslashes, backticks and brackets are escaped, so Markdown sees the login as its first code."""
    if requester is None:
        return REQUESTER_DISK % loopback_base
    return "요청자: %s(%s) · 역할 %s · 신원 출처 %s%s" % (
        md_cell(literal_text(one_line(requester.name))),
        inline_code(one_line(requester.login)),
        requester.role,
        REQUESTER_SOURCES[requester.source],
        REQUESTER_PERSON_TAIL if requester.is_person() else REQUESTER_AGENT_TAIL,
    )


# The guidance clause pins.md adds while figure pins are open: a pin with an el, or a region pin on a figure document
# (docs/handbook/api.md §그림 핀의 행). A figure pin's fix is in the figure repository, never in the LaTeX document.
FIGURE_GUIDANCE = (
    " · 그림 핀(메모 앞 «요소 이름»)의 위치 칸은 그 요소를 그린 코드 줄이다 — 그 줄을 고친다 · "
    "'공통 부품: 파일:줄' 은 여러 그림이 함께 쓰는 정의라, 요청이 공통 모양에 관한 것이면 한 그림만 덮어쓰지 말고 사람에게 묻는다 · "
    "닫기 전에 그림 저장소에서 그림을 다시 렌더한다(그림 문서에는 /api/rebuild 가 없다) · "
    "'요소 잃음' = 지금 그림의 지도에 그 요소가 없다, 추측해 닫지 말고 보고한다 · "
    "위치 칸이 쪽·영역뿐인 그림 핀은 코드 줄이 없다 — 고칠 곳은 LaTeX 문서가 아니라 그림 저장소에서 쪽·영역·«요소 이름»·메모로 "
    "그 요소를 그린 곳(스크립트나 디자인 파일)을 찾는다(못 찾으면 닫지 말고 사람에게 묻거나 보고) · "
    "요소가 디자인 도구에서 왔으면 고치지 말고 보고한다"
)


# A suggested edit in pins.md (docs/adr/0020-suggested-edit-pins.md D3): the number-cell marker by the suggestion's
# state, the memo cell of a pin whose author wrote the text alone, and the `## 제안 문안` section's heading suffix and
# line for a text that deletes the range. JSON (GET /api/pins/N's suggest.text) is the authority on the exact bytes.
SUGGEST_MARKS: dict[SuggestState, str] = {
    "ready": "제안 수정",
    "changed": "제안 수정(원문 바뀜)",
    "unknown": "제안 수정(확인 불가)",
}
SUGGEST_ONLY_NOTE = "(제안 문안만)"
SUGGEST_HEADINGS: dict[SuggestState, str] = {
    "ready": "바꿀 준비됨",
    "changed": "원문 바뀜 — 넣지 않는다",
    "unknown": "확인 불가 — 넣지 않는다",
}
SUGGEST_DELETES = "(이 줄 범위를 지운다)"
# The line under a block's heading whose text adds characters that would hide or reorder text to its base
# (limn.pins.suggestion.hidden_added, docs/adr/0029-text-documents.md D7): which ones, and what to do before applying it.
SUGGEST_HIDDEN = (
    "숨은 문자: 원문에 없는 %s — 보이지 않거나 글 순서를 바꾸는 문자다. 넣기 전에 그 문자가 필요한지 답글로 묻는다"
)
# The guidance clause while an open pin carries a suggestion, and its legend entry while the marker shows.
SUGGEST_GUIDANCE = (
    " · 제안 수정 핀은 메모를 다시 쓰지 말고 `suggest.text` 를 위치 칸의 줄 범위에 넣는다 · "
    "넣기 전에 앞뒤 글과 대조해, 뜻이 그대로인 명백한 오타·문장 오류만 최소로 고치고 고친 곳을 닫기 답글에 적는다 · "
    "모순처럼 고칠 길이 여럿이거나 뜻을 바꿔야 하면 넣지 말고 답글로 묻는다 · "
    "`원문 바뀜`·`확인 불가` 면 넣지 말고 답글로 알린다"
)
SUGGEST_LEGEND = (
    " · '제안 수정' = 작성자가 바꿀 글을 직접 썼다, 아래 '## 제안 문안' 의 글을 위치 칸의 줄 범위에 넣는다"
    "(명백한 오타·문장 오류만 최소로 고쳐 알린다. '(원문 바뀜)'·'(확인 불가)' 가 붙으면 넣지 말고 답글로 알린다)"
)


# A HWP or Word document's pins: what their numbers are and how the file is read and edited (skills/limn/SKILL.md).
PARAGRAPH_GUIDANCE = (
    " · HWP·Word 문서의 위치(`L41-L43`)는 문단 번호다 — 파일을 글로 열지 말고 `limn para show <파일> 41-43` 으로 읽고 "
    "`limn para set`·`insert`·`delete` 로 고친다(제안 수정의 글도 한 줄이 문단 하나다) · 이 명령이 고치지 않는 것"
    "(표의 행·열, 그림, 서식, Word의 글상자)은 이유를 답글로 남기고 핀을 열어 둔다"
)


# A translation pair in pins.md (docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md §7): the head
# line of each declared pair, the guidance clause while a pair is linked, the number-cell marker of an open pin with a
# pair place and its legend entry, and the rows of the `## 번역 짝` section. An instance without a pair has none of them.
PAIR_LINE = "번역 짝: %s(`%s`) → %s(`%s`)"
PAIR_ON = " · 연결 켜짐"
PAIR_OFF = " · 연결 꺼짐 — 핀이 찍힌 문서만 고친다"
PAIR_OFF_UNREAD = " · 연결 꺼짐(연결 상태 파일을 읽지 못함) — 핀이 찍힌 문서만 고친다"
PAIR_PENDING = " · 짝 자리: 다시 계산 중"
PAIR_GUIDANCE = " · 연결이 켜진 번역 짝 문서의 핀은 아래 '## 번역 짝' 의 짝 자리를 함께 읽는다 · 뜻이 바뀌는 수정(내용을 더하거나 뺌, 주장·수치·용어를 바꿈)은 두 문서에 함께 반영하고 한 커밋에 담는다 · 표현만 다듬는 수정은 핀이 찍힌 문서만 고친다 · 어느 쪽인지 가리기 어려우면 두 문서를 맞춘다 · 짝 자리는 짝이 시작하는 자리다, 앞뒤 문단까지 읽어 범위를 확인한다 · 짝 문서를 고치기 직전에 이 파일의 '번역 짝:' 줄을 다시 읽는다 · 닫을 때 `changes` 에는 실제로 고친 파일의 줄 범위를 모두 적는다(두 문서를 고쳤으면 두 파일 모두) · 질문 핀·제안 수정·담당이 사람인 핀·검토 대기의 규칙이 이 안내보다 먼저다"
PAIR_MARKER = "번역 짝"
PAIR_LEGEND = " · '번역 짝' = 다른 언어판에 짝 자리가 있다, 아래 '## 번역 짝' 에서 찾는다"
PAIR_SECTION = "## 번역 짝"
PAIR_LEVEL_WORDS = {"block": "문단", "group": "구간", "section": "절"}
PAIR_RANGE_TAIL = " — 짝 문단을 가리지 못했다, 이 범위에서 찾는다"
PAIR_EMPTY_TAIL = " — 이 언어판에는 짝이 없다"
PAIR_LAG_PENDING = " · 원문이 앞선 문단: 다시 계산 중"
PAIR_LAG_UNAVAILABLE = " · 원문이 앞선 문단: 확인 불가(git 이력을 읽지 못함)"
LAG_HEAD = "## 원문이 앞선 문단 %d곳 — `%s` → `%s`"
LAG_GUIDANCE = (
    "확인할 후보다, 이 목록에 없다고 두 문서의 뜻이 같다는 보증은 아니다 · 사용자가 시킬 때만 처리한다 · "
    "행마다 원문 범위를 읽고 번역문 범위를 같은 뜻으로 맞춘다 · 원문은 고치지 않는다 · "
    "뜻이 이미 같으면 고치지 않고 그 행을 보고한다 · 번역문의 그 범위를 고치면 목록에서 빠진다 · "
    "'가리지 못함' 은 두 쪽 모두 커밋 전이라 앞뒤를 알 수 없다는 뜻이다"
)
LAG_WHY_WORDS = {
    "changed": "원문 바뀜",
    "untranslated": "번역 없음",
    "source_removed": "원문에서 지워짐",
    "unsure": "가리지 못함",
}
LAG_SINCE = " · 번역문 %s(%s) 뒤"
# The level's word a row that is not one block ends with (spec §7: a group's row ends with ' · 구간'; a section's, by
# the same rule, with ' · 절').
LAG_LEVEL_TAILS = {"block": "", "group": " · 구간", "section": " · 절"}
LAG_REST = "외 %d곳 — GET %s/api/pair?doc=%s"
MD_ROWS = 50  # rows of one pair's lag list pins.md lists; the rest is one line naming GET /api/pair


def pair_head_line(line: PairLine) -> str:
    """One declared pair's head line: the two documents by name and key, and whether the pair is linked - with why
    not when its state file could not be read, and that its places are being computed again when they are."""
    text = PAIR_LINE % (
        md_cell(line.source_name),
        line.source_key,
        md_cell(line.translation_name),
        line.translation_key,
    )
    if not line.linked:
        return text + (PAIR_OFF_UNREAD if line.link_error is not None else PAIR_OFF)
    lag = {"none": "", "pending": PAIR_LAG_PENDING, "unavailable": PAIR_LAG_UNAVAILABLE}[line.lag]
    return text + PAIR_ON + (PAIR_PENDING if line.places_pending else "") + lag


def _place_where(place: Place) -> str | None:
    """Where a place stands as pins.md writes it: its line ranges joined with a comma (', …' when there were more),
    or the line an empty side stands after ('L61 뒤') or before ('L3 앞'); None for a side in a document with no block,
    which has neither."""
    if place.ranges:
        where = ", ".join("%s L%d-L%d" % (md_cell(r.file), r.lo, r.hi) for r in place.ranges)
        return where + (", …" if place.more else "")
    if place.after is not None:
        return "%s L%d 뒤" % (md_cell(place.after.file), place.after.line)
    if place.before is not None:
        return "%s L%d 앞" % (md_cell(place.before.file), place.before.line)
    return None


def lag_row_text(row: LagRow) -> str:
    """One row of a '## 원문이 앞선 문단' section: the source side → the translation side, what happened, the
    translation's base commit by git's short name and its date when there is one, and the level's word when the row
    is not one block."""
    since = "" if row.since is None else LAG_SINCE % (md_cell(row.since.short), row.since.at[:10])
    sides = " → ".join(_place_where(place) or "—" for place in (row.source, row.translation))
    return "- %s · %s%s%s" % (sides, LAG_WHY_WORDS[row.why], since, LAG_LEVEL_TAILS[row.level])


def lag_md(sections: Sequence[LagSection], base: str) -> list[str]:
    """The '## 원문이 앞선 문단' sections (spec §7), one per pair in the order given: a heading with the count and the
    two keys, the guidance paragraph, then the first MD_ROWS rows and, past them, one line naming the GET that pages
    the rest."""
    out: list[str] = []
    for section in sections:
        rows = section.rows
        out += ["", LAG_HEAD % (len(rows), section.source_key, section.translation_key), "", LAG_GUIDANCE, ""]
        out += [lag_row_text(row) for row in rows[:MD_ROWS]]
        if len(rows) > MD_ROWS:
            out.append(LAG_REST % (len(rows) - MD_ROWS, base, section.source_key))
    return out


def pair_place_text(at: PinPlace) -> str:
    """Where a pin place stands, as one `## 번역 짝` row's tail: the line ranges joined with a comma (', …' when there
    were more), or the line an empty side stands after ('L61 뒤') or before ('L3 앞') - no place cell at all for a side
    in a document with no block, which has neither - then the level's word and, for a place that is not one block,
    what that means."""
    place = at.place
    where = _place_where(place) or ""
    tail = PAIR_RANGE_TAIL if place.ranges else PAIR_EMPTY_TAIL
    word = PAIR_LEVEL_WORDS[place.level]
    cells = ("`%s`" % at.doc, where, word)
    return " · ".join(cell for cell in cells if cell) + ("" if place.level == "block" else tail)


def shown_places(pairs: PairsMd | None) -> Mapping[int, PinPlace]:
    """The pin places pins.md shows: those in a document of a linked pair - an unlinked pair adds its head line only."""
    if pairs is None:
        return {}
    linked = {key for line in pairs.lines if line.linked for key in (line.source_key, line.translation_key)}
    return {pid: at for pid, at in pairs.places.items() if at.doc in linked}


def pairs_md(rows: Sequence[Record], places: Mapping[int, PinPlace]) -> list[str]:
    """The `## 번역 짝` section: one row per open pin in rows with a place in places, by number. [] when there is
    none."""
    open_ids = {r.get("id") for r in rows}
    shown = [pid for pid in sorted(places) if pid in open_ids]
    if not shown:
        return []
    return ["", PAIR_SECTION, ""] + ["- #%d · %s" % (pid, pair_place_text(places[pid])) for pid in shown]


def suggest_marker(r: Record, facts: PinFacts) -> str:
    """The number-cell marker of a pin's suggested edit - '제안 수정', or with '(원문 바뀜)' / '(확인 불가)' when its
    lines no longer read as its base or cannot be compared - and "" for a pin without one. A state the edge did not
    give counts as unknown, so a suggestion is never shown as ready unchecked."""
    if suggestion_of(r.get("suggest")) is None:
        return ""
    return SUGGEST_MARKS[facts.suggest_state or "unknown"]


# A verdict pin in pins.md (docs/superpowers/specs/2026-10-26-verdict-pins.md §pins.md): the number-cell marker
# '판정 <key>' - '(쪽 전체)' added for a whole page's target - the memo cell of a pin whose author picked the verdict
# alone, the legend entry and the guidance clause, both only while an open verdict pin is listed.
VERDICT_MARK = "판정 "
VERDICT_WHOLE_PAGE = "(쪽 전체)"
VERDICT_ONLY_NOTE = "(판정만)"
VERDICT_LEGEND = (
    " · '판정 X' = 작성자가 버튼으로 고른 판정이다(메모 첫 낱말보다 앞선다) · "
    "'(쪽 전체)' = 그 쪽의 그림(그림 문서) 또는 그 쪽(보기 전용 PDF)에 대한 판정"
)
# A verdict pin that a newer explicit verdict pin (one with a `verdict` field) about the same target supersedes
# (limn.pins.verdict.superseded_by, ADR-0023; the server does not read a memo's first word):
# the number-cell marker '#N로 대체됨' right after '판정 <key>' (superseded_marker), and - only while one is listed - a
# legend entry and a guidance clause after the verdict ones, so a sheet without such a pin keeps every byte.
VERDICT_SUPERSEDED = " 대체됨"
VERDICT_SUPERSEDED_LEGEND = (
    " · '#N로 대체됨' = 같은 대상에 JSON verdict 가 있는 더 새 판정 핀 #N 이 있다(이 핀은 실행하지 않는다)"
)
VERDICT_SUPERSEDED_GUIDANCE = (
    " · '판정 X' 다음에 '#N로 대체됨'이 붙은 판정 핀은 같은 대상에 JSON `verdict` 가 있는 더 새 판정 핀 #N 이 있다고 "
    "서버가 알린 핀이다 — 이 핀은 실행하지 않는다. 대상 풀기와 사람 담당·남이 처리 중인 핀 확인은 그대로 하고, "
    "닫기 직전에 이 핀을 다시 읽어 표시가 그대로면 '#N 판정이 앞섭니다' 답글로 닫는다 · "
    "서버는 메모 첫 낱말로 쓴 옛 판정 핀을 읽지 않으므로 #N 이 지금 판정이라는 뜻은 아니다: "
    "어느 핀을 실행할지는 옛 판정 핀과 저장소의 규칙으로 같은 대상인 핀까지 세는 위 규칙이 가리고, "
    "이 표시가 없다고 지금 판정인 것도 아니다"
)
# The guidance clause around the history link's base URL (verdict_guidance puts the base between the two).
VERDICT_GUIDANCE_HEAD = (
    "판정 핀(번호 칸 '판정 X', 그리고 그 저장소가 첫 낱말 규칙을 쓰면 메모 첫 낱말이 판정 낱말인 옛 핀)은 "
    "그 문서 저장소의 규칙대로 처리한다 · 두 꼴이 함께 있으면 '판정 X'가 앞선다 · "
    "한 대상의 판정은 그 대상으로 풀리는 판정 핀(닫힌 것도, GET "
)
VERDICT_GUIDANCE_TAIL = (
    "/api/pins?all=1) 가운데 번호가 가장 큰 핀이다 · "
    "그보다 작은 열린 판정 핀은 실행하지 않고 '#N 판정이 앞섭니다' 답글을 남기고 닫는다 · "
    "사람 담당·남이 처리 중인 판정 핀은 순서에는 넣되 잡거나 닫지 않고, 그 대상은 기다린다 · "
    "같은 대상의 나머지 열린 판정 핀을 잡고 시작하고, 내보내기 직전에 다시 확인한다 · "
    "닫을 때 답 첫 줄에 '대상: <대상 ID>' 를 적는다 · "
    "대상을 풀 수 없는 더 큰 번호의 판정 핀이 있으면 그 대상은 실행하지 않고 답글로 묻는다"
)


def verdict_guidance(base: str) -> str:
    """The guidance clause while an open verdict pin is listed, its history link on base (the URL the curl examples
    use): how the two kinds of verdict pin are told apart and ordered per target, which to act on and which to close
    as superseded, whom to wait for, and the target line a close starts with."""
    return " · " + VERDICT_GUIDANCE_HEAD + base + VERDICT_GUIDANCE_TAIL


def verdict_marker(r: Record, heading: DocHeading | None) -> str:
    """The number-cell marker of a verdict pin - '판정 <key>', with '(쪽 전체)' when the pin is about a whole page's
    target on its document (limn.pins.verdict.whole_page_target: heading is the pin's document, None when the instance
    does not serve it) - and "" for a pin without a verdict (a stored value that is no key counts as none). The key is
    printed as stored: it holds no '|' or line break."""
    verdict = verdict_of(r)
    if verdict is None:
        return ""
    whole = heading is not None and whole_page_target(r, heading.has_element_map, heading.view_only)
    return VERDICT_MARK + verdict + (VERDICT_WHOLE_PAGE if whole else "")


def superseded_marker(current: int) -> str:
    """The number-cell marker of a superseded verdict pin - '#16으로 대체됨', current the number of the newest explicit
    verdict pin about its target. The particle follows the number's Korean reading (josa_ro)."""
    return "#%d%s%s" % (current, josa_ro(current), VERDICT_SUPERSEDED)


def code_fence(text: str) -> str:
    """The backtick fence that holds text verbatim in a Markdown code block: one backtick longer than the longest run
    of backticks in text, and at least three - no line of text can then close the block early."""
    longest = max((run.end() - run.start() for run in re.finditer("`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _number_of(row: tuple[Record, PinFacts]) -> int:
    """The pin's number, which the sections below the open tables are ordered by."""
    record: Mapping[str, object] = row[0]
    pid = record["id"]
    return pid if is_int(pid) else 0


def suggestions_md(rows: Sequence[tuple[Record, PinFacts]], base: str, sectioned: bool) -> list[str]:
    """The `## 제안 문안` section: one block per open pin in rows that carries a suggested edit, by id - a heading
    '### #<id> · <location> · <state>' (the location as the location column has it, after the document key in a
    sectioned sheet, like the review table), then - when the text adds characters that would hide or reorder text to its
    base - the SUGGEST_HIDDEN line naming them, then the text in a code fence long enough to hold it (code_fence), or
    SUGGEST_DELETES for an empty text. The text's lines are written as they are: the block is the same text as
    GET <base>/api/pins/N's suggest.text, which the section names as the authority. [] when no such pin is open."""
    picked = [(r, f, suggestion_of(r.get("suggest"))) for r, f in sorted(rows, key=_number_of)]
    shown = [(r, f, s) for r, f, s in picked if s is not None]
    if not shown:
        return []
    out = [
        "",
        "## 제안 문안",
        "",
        "정확한 바이트의 정본은 GET %s/api/pins/N 의 suggest.text 다. 아래 블록은 같은 글이다." % base,
    ]
    for r, f, suggestion in shown:
        where = (
            md_cell(region_text_of(r))
            if is_region_pin(r)
            else "%s L%s-L%s" % (md_cell(f.location), md_cell(r.get("lo")), md_cell(r.get("hi")))
        )
        if sectioned:
            where = "`%s` · %s" % (md_cell(f.doc_key), where)
        out += ["", "### #%s · %s · %s" % (r["id"], where, SUGGEST_HEADINGS[f.suggest_state or "unknown"])]
        if not suggestion.text:
            out.append(SUGGEST_DELETES)
            continue
        added = hidden_added(suggestion)
        if added:
            out.append(SUGGEST_HIDDEN % ", ".join("%s %d개" % (name, n) for name, n in added))
        fence = code_fence(suggestion.text)
        out += [fence, *suggestion.text.split("\n"), fence]
    return out


def element_quote(r: Record) -> str:
    """A figure pin's element name in front of its note, «label» - always, with no length condition, when the pin has
    a well-formed el with a label; "" otherwise (docs/handbook/api.md §그림 핀의 행)."""
    el = element_of(r.get("el"))
    return "«%s» " % md_cell(el.label) if el is not None and el.label else ""


def _plain_relative(path: str) -> bool:
    """Is path one an agent may be told to open: canonical and relative (limn.platform.text.is_canonical_path - no
    '..', '.', empty part, leading '/', backslash or NUL), with no dot-named part (.git, .env, a hidden folder)?"""
    return is_canonical_path(path) and not any(part.startswith(".") for part in path.split("/"))


def shared_part_path(scope: str, impl_file: str) -> str | None:
    """A shared part's file relative to --manuscript: impl_file (relative to the document's folder) under scope (the
    folder relative to --manuscript, "" for the manuscript root itself), joined as text - nothing is opened. None when
    it may not be shown: impl_file is longer than a map allows (MAP_MAX_PATH), or it or the joined path is not a plain
    relative path (_plain_relative), so a hand-edited pins.jsonl line never puts '..', an absolute path or a
    dot folder in an agent's work list."""
    if len(impl_file) > MAP_MAX_PATH or not _plain_relative(impl_file):
        return None
    joined = scope + "/" + impl_file if scope else impl_file
    return joined if _plain_relative(joined) else None


def shared_part_md(r: Record, facts: PinFacts) -> str:
    """'공통 부품: <file>:<lo>-<hi>' for a figure pin whose element names its shared implementation (el.impl): the file
    is el.impl.file placed under facts.impl_scope by shared_part_path (relative to --manuscript, like the location
    column), the lines as stored; "" otherwise - the one place this rule is applied. Printed only for what a request
    could have stored (limn.pins.editing.location.parse_el): 1 <= lo <= hi <= MAP_MAX_LINE and a shown path, and
    never the stored file alone in place of a folder the edge did not give (impl_scope None)."""
    el = element_of(r.get("el"))
    if el is None or el.impl is None or facts.impl_scope is None:
        return ""
    impl = el.impl
    if not (1 <= impl.lo <= impl.hi <= MAP_MAX_LINE):
        return ""
    shown = shared_part_path(facts.impl_scope, impl.file)
    if shown is None:
        return ""
    return "공통 부품: %s:%d-%d" % (md_cell(shown), impl.lo, impl.hi)


def claim_guidance(base: str) -> str:
    """The line after the close instruction: how to claim a pin before working on it, what a 409 means, and how to
    give the claim up. base is the URL the curl examples use."""
    return (
        "처리를 시작하는 핀은 먼저 잡는다 — `curl -X POST -H 'Content-Type: application/json' -d '{\"eta_min\":15}' "
        "%s/api/pins/N/claim`(eta_min = 예상 분, 번호 칸에 '처리 중(이름, 약 N분)' 으로 보인다) · 고치기 직전에 그 핀 하나만 "
        "잡는다 · 409 면 다른 쪽이 잡은 핀이니 건너뛴다 · 포기하면 `%s/api/pins/N/unclaim`" % (base, base)
    )


THREAD_MD_SHOW = 3  # number of current-round thread posts shown in pins.md's note column (from the end)
THREAD_MD_CHARS = 200  # character count for one of those posts - the full text is via GET /api/pins/N


def thread_md(r: Record, facts: PinFacts) -> str:
    """The current round's thread (facts.round), appended after pins.md's note column: "[스레드 2건] 서준: ... ⏎ 다시 연 이유(서준): ...".
    Included so an agent never misses a follow-up question or reopen reason. If long, only the last THREAD_MD_SHOW entries are shown; the rest via GET /api/pins/N."""
    msgs = [m for m in facts.round if m.ev != "close" and (m.text or m.ev is None)]
    if not msgs:
        return ""
    shown = msgs[-THREAD_MD_SHOW:]
    parts: list[str] = []
    for m in shown:
        by = m.by or {}
        name = by.get("name") or by.get("login") or "?"
        label = "다시 연 이유(%s)" % name if m.ev == "reopen" else "담당 바꿈(%s)" % name if m.ev == "assign" else name
        parts.append("%s: %s" % (label, flat(m.text, THREAD_MD_CHARS)))
    more = len(msgs) - len(shown)
    head = "[스레드 %d건%s]" % (len(msgs), ", 앞 %d건은 GET /api/pins/%s" % (more, r.get("id")) if more else "")
    return head + " " + " ⏎ ".join(parts)


def review_md(rows: Sequence[tuple[Record, PinFacts]], sectioned: bool) -> list[str]:
    """The "awaiting review" subsection at the bottom of pins.md - pins closed by an agent that a person hasn't confirmed yet. A
    different 4-column table from the open table, so it's never misread as open pins. The expected confirmer is the author (anyone
    can confirm, but the viewer suggests the author). No subsection at all if empty."""
    if not rows:
        return []
    out = [
        "",
        "## 검토 대기 %d건 — 사람이 확인할 차례. 에이전트는 다시 처리하지 않는다(다시 열리면 위 열린 표로 돌아온다)"
        % len(rows),
        "",
        "| # | 위치 | 확인할 사람 | 닫을 때 남긴 답 |",
        "|---|---|---|---|",
    ]
    for r, f in sorted(rows, key=_number_of):
        syms = ["%s" % r.get("id")] + (["질문"] if r.get("kind_req") == "question" else [])
        loc = location_col(r, f)
        if sectioned:
            loc = "`%s` · %s" % (md_cell(f.doc_key), loc)
        who_ = _text_in(r.get("author"), "name") or _text_in(r.get("author"), "login") or "작성자 기록 없음"
        ans = flat(r.get("close_reply"), THREAD_MD_CHARS) or "(설명 없이 닫힘)"
        if r.get("close_ref"):
            ans += " (%s)" % flat(r["close_ref"], 80)
        out.append("| %s | %s | %s | %s |" % (md_cell(" · ".join(syms)), loc, md_cell(who_), md_cell(ans)))
    return out


def close_guidance(base: str) -> str:
    """The guidance every sheet begins with: how a pin is closed and what is said with it, how a question is answered,
    and who confirms. base is the URL the curl examples use."""
    return (
        "처리한 핀은 닫는다 — 닫을 때 `changes` 에 이 핀 때문에 바꾼 줄 범위를, `ref` 에 `PR #번호 (커밋 해시)` 를 적는다: "
        "`curl -X POST -H 'Content-Type: application/json' "
        '-d \'{"reply":"무엇을 고쳤는지(≤500자)","ref":"PR #12 (커밋 해시)",'
        '"changes":[{"file":"main.tex","lo":12,"hi":14}]}\' '
        "%s/api/pins/N/close`(본문 생략 가능, 그러면 옛 방식처럼 사유 없이 닫힘. `changes` 의 줄 번호는 `ref` 의 "
        "커밋이 만든 판 기준 — 스쿼시 머지 뒤 닫으면 머지된 main 기준, 경로는 위치 칸 기준. "
        "핀마다 커밋을 나누면 더 좋지만 필수는 아니다) · "
        "줄 번호는 갱신 시각 기준이니 원문을 다시 읽고 고친다 · "
        "'질문' 핀은 원고를 고치지 말고(질문이 수정을 뜻할 때만 고친다) `curl -X POST -H 'Content-Type: application/json' "
        '-d \'{"text":"답(≤1000자)"}\' %s/api/pins/N/reply` 로 답한 뒤 닫는다 · '
        "에이전트가 닫은 핀은 완료가 아니라 검토 대기로 간다(사람이 뷰어에서 [확인]) — 머리말 '요청자:' 줄의 신원 출처가 "
        "사람 신원(테일넷 헤더·프록시 헤더·로컬 소유자)이면 그 사람이 내가 일하는 사용자일 때만 닫고 "
        '본문에 `"review":true` 를 넣는다(아니면 닫지 말고 토큰을 요청한다) · 검토 대기 핀은 다시 처리하지 않는다 · '
        "에이전트는 확인(confirm)하지 않는다 — `/api/pins/N/confirm` 은 사람 신원(테일넷 헤더)이 없으면 403"
        % (base, base)
    )


# The guidance clauses for what a sheet may hold: %d pins handed to a person, a reader on another machine, a run that knows
# its repository, and pins that are regions of a PDF without line numbers.
PERSON_GUIDANCE = (
    " · 번호 칸에 `→ @이름` 이 붙은 핀 %d건은 담당이 사람인 핀이다 — 요청한 사용자가 그 핀을 "
    "명시적으로 시키지 않으면 건너뛴다(`참고 @이름`은 알림만 간 참고용 태그라 건너뛰지 않는다)"
)
REMOTE_GUIDANCE = " · 원격: `curl -s %s/pins.md`"
REPOSITORY_GUIDANCE = (
    " · 처리 전 자기 체크아웃의 `git remote get-url origin` 이 위 저장소와 같은지 확인(URL 의 사용자 정보 `사용자@`·`사용자:비밀번호@` 는 빼고 본다. ssh 사용자 이름은 남아 있다). "
    "다르면 다른 논문의 핀이니 멈춘다"
)
REGION_GUIDANCE = (
    " · 보기 전용 PDF 의 핀은 줄 번호가 없다 — 쪽·영역 글자(«…»)·메모로 무엇을 가리키는지 판단하고, "
    "고칠 곳은 LaTeX 문서에서 찾는다(못 찾으면 닫지 말고 보고)"
)


class _Marks(NamedTuple):
    """The markers of one open pin's number cell, as shown and in that order, and which of those that the guidance or the
    legend explains are among them. for_person: it is handed to a person, and an agent skips it."""

    shown: tuple[str, ...]
    verdict: bool
    superseded: bool
    for_person: bool
    paired: bool
    suggested: bool


def _tags(logins: Sequence[str], people: Mapping[str, Record]) -> str:
    """The @-tags of these logins, each by its person's name where people has one."""
    return ", ".join("@%s" % ((people.get(login) or {}).get("name") or login) for login in logins)


def _marks_of(r: Record, f: PinFacts, page: PinsMdInput, heading: DocHeading | None, paired: bool) -> _Marks:
    """The markers of an open pin on the document heading (None: one the instance does not serve). A verdict comes
    first, right after the number: what the pin is comes before how to treat it. Then what most needs to be looked at
    again: reopened, the person it is handed to, a question. paired: it has a pair place ('## 번역 짝', PAIR_LEGEND)."""
    verdict = verdict_marker(r, heading)
    superseded = superseded_marker(f.superseded_by) if verdict and f.superseded_by is not None else ""
    suggested = suggest_marker(r, f)
    shown = (
        verdict,
        superseded,  # a newer verdict pin about the same target is its current verdict
        "다시 열림" if f.reopened else "",
        "→ " + _tags(f.addressed, page.people) if f.addressed else "",
        "참고 " + _tags(f.fyi, page.people) if f.fyi else "",  # FYI @-tags - notification only, never skipped
        "질문" if r.get("kind_req") == "question" else "",
        f.badge,
        claim_md(r, page.now) if claim_holds(r, page.now) else "",
        "수정됨" if r.get("edited_at") else "",
        "위치 잃음" if r.get("stale") else "",
        "요소 잃음" if f.el_sync == "lost" else "",  # the current map no longer has the element (FIGURE_GUIDANCE)
        PAIR_MARKER if paired else "",
        suggested,  # the exact text is in the 제안 문안 section (SUGGEST_GUIDANCE)
    )
    return _Marks(
        tuple(filter(None, shown)),
        verdict=bool(verdict),
        superseded=bool(superseded),
        for_person=bool(f.addressed),
        paired=paired,
        suggested=bool(suggested),
    )


def _note_cell(r: Record, f: PinFacts, marks: _Marks, named: bool) -> str:
    """The memo cell of an open pin behind its quote: the author when named says so, the note - or what stands for an
    empty one of a pin that is a verdict or a suggested edit alone -, a figure's shared part and the thread."""
    note = md_cell(r.get("note") or "", newline=" ⏎ ")
    if (marks.suggested or marks.verdict) and not _text_in(r, "note").strip():
        note = VERDICT_ONLY_NOTE if marks.verdict else SUGGEST_ONLY_NOTE
    if part := shared_part_md(r, f):
        note = note + " ⏎ " + part if note else part
    if thread := thread_md(r, f):
        note = (note + " ⏎ " if note else "") + md_cell(thread)
    author_name = _text_in(r.get("author"), "name") if named else ""
    # '[name]' rather than '@name' - so it's never misread as an @-tag (observed)
    return "[%s] " % md_cell(author_name) + note if author_name else note


class _OpenRow(NamedTuple):
    """One open pin as the sheet lists it: the key of its document, its table row, its markers and whether its memo
    begins with a quote of rendered text, which the legend explains (a figure's «label» is FIGURE_GUIDANCE's)."""

    doc_key: str
    text: str
    marks: _Marks
    quoted: bool


def _open_rows(openn: Sequence[tuple[Record, PinFacts]], page: PinsMdInput) -> list[_OpenRow]:
    """The table rows of the open pins, in their order."""
    headings = {d.key: d for d in page.docs}
    places = shown_places(page.pairs)
    # The author's name is prefixed to the note only when there are 2+ authors (by login; legacy pins with no author
    # count as one group) - docs/handbook/api.md §메모 칸의 덧붙임.
    named = len({_text_in(r.get("author"), "login") for r, _ in openn}) > 1
    rows: list[_OpenRow] = []
    for r, f in openn:
        marks = _marks_of(r, f, page, headings.get(f.doc_key), r["id"] in places)
        label = element_quote(r)
        quote = label or render_quote(r, f)
        cells = (
            md_cell(" · ".join(("%s" % r.get("id"), *marks.shown))),
            page_col(r),
            location_col(r, f),
            range_label(r),
            quote + _note_cell(r, f, marks, named),
        )
        rows.append(_OpenRow(f.doc_key, "| %s | %s | %s | %s | %s |" % cells, marks, bool(quote) and not label))
    return rows


@dataclass(frozen=True)
class _Regions:
    """Which kinds of pins without a line of the manuscript are open: figure pins and regions of a view-only PDF."""

    figure: bool
    view_only: bool


def _regions_of(openn: Sequence[tuple[Record, PinFacts]], docs: Sequence[DocHeading]) -> _Regions:
    """A region pin is a view-only PDF's - unless it points at a figure: a pin with an element, or any region pin on a
    figure document (a pick that fell back to a region). Its fix is in the figure repository, not in LaTeX."""
    figure_docs = {d.key for d in docs if d.has_element_map}
    figure = view_only = False
    for r, f in openn:
        region = is_region_pin(r)
        if element_of(r.get("el")) is not None or (region and f.doc_key in figure_docs):
            figure = True
        elif region:
            view_only = True
    return _Regions(figure, view_only)


def _guidance(page: PinsMdInput, base: str, is_remote: bool, rows: Sequence[_OpenRow], regions: _Regions) -> str:
    """The guidance paragraph: how any pin is worked (close_guidance), then a clause for each thing this sheet holds."""
    listed = {row.doc_key for row in rows}
    for_people = sum(row.marks.for_person for row in rows)
    clauses = (
        (for_people, PERSON_GUIDANCE % for_people),
        (is_remote, REMOTE_GUIDANCE % base),
        (page.repo, REPOSITORY_GUIDANCE),
        (regions.view_only, REGION_GUIDANCE),
        (regions.figure, FIGURE_GUIDANCE),
        (any(d.numbers_paragraphs and d.key in listed for d in page.docs), PARAGRAPH_GUIDANCE),
        (any(row.marks.suggested for row in rows), SUGGEST_GUIDANCE),
        (any(row.marks.verdict for row in rows), verdict_guidance(base)),
        (any(row.marks.superseded for row in rows), VERDICT_SUPERSEDED_GUIDANCE),
        (page.pairs is not None and any(line.linked for line in page.pairs.lines), PAIR_GUIDANCE),
    )
    return close_guidance(base) + "".join(clause for holds, clause in clauses if holds)


def _legend(rows: Sequence[_OpenRow]) -> list[str]:
    """The legend line, with an entry for each marker of the sheet that LEGEND itself does not explain; [] when no row
    has a marker or a quote."""
    if not any(row.marks.shown or row.quoted for row in rows):
        return []
    entries = (
        (any(row.marks.paired for row in rows), PAIR_LEGEND),
        (any(row.marks.suggested for row in rows), SUGGEST_LEGEND),
        (any(row.marks.verdict for row in rows), VERDICT_LEGEND),
        (any(row.marks.superseded for row in rows), VERDICT_SUPERSEDED_LEGEND),
    )
    return [LEGEND + "".join(entry for holds, entry in entries if holds)]


def _is_sectioned(docs: Sequence[DocHeading], listed: Collection[str]) -> bool:
    """Whether the open pins are grouped by document: with more than one, with a pin (listed: their document keys) of
    another than the only one, and for a figure, Markdown, HWP or Word document alone too - its title (and a figure's
    기준 line) says what its pins are."""
    return (
        len(docs) > 1
        or any(key != docs[0].key for key in listed)
        or any(d.has_element_map or d.renders_in_browser or d.numbers_paragraphs for d in docs)
    )


def _built_from(d: DocHeading) -> tuple[str, str] | None:
    """The commit and the time of a document's pages, None when either is not known (docs/handbook/api.md §머리줄)."""
    return (d.head, d.built_at) if d.head and d.head != "-" and d.built_at else None


def _single_head(d: DocHeading) -> list[str]:
    """The head lines about the one document of a sheet without sections: which commit its lines are of."""
    built = _built_from(d)
    if built is None:
        return []
    return [
        "기준: %s · 빌드 %s" % built,
        "다른 체크아웃에서 처리하면 먼저 `git rev-parse --short HEAD` 가 같은지 확인",
    ]


def _sectioned_head(page: PinsMdInput, rows_by_doc: Mapping[str, Sequence[str]]) -> list[str]:
    """The head lines of a sheet with sections: each document with its count of open pins, the translation pairs, and
    how the sections are read."""
    known = {d.key for d in page.docs}
    parts = [
        "%s(`%s`%s) %d건"
        % (md_cell(d.name), d.key, ", 보기 전용" if d.view_only else "", len(rows_by_doc.get(d.key, ())))
        for d in page.docs
    ]
    parts += [
        "설정에 없는 문서(`%s`) %d건" % (md_cell(key), len(rows))
        for key, rows in rows_by_doc.items()
        if key not in known
    ]
    return [
        "문서: " + " · ".join(parts),
        *(pair_head_line(line) for line in (page.pairs.lines if page.pairs is not None else ())),
        "핀은 아래 문서별 소절(`## 이름 · 키 · 경로`)로 묶였다 — 위치 칸의 경로는 `--manuscript` 기준. "
        "소절의 `기준:` 커밋이 다른 체크아웃에서 처리하면 먼저 `git rev-parse --short HEAD` 가 같은지 확인",
    ]


TABLE_HEAD = ("| # | 쪽 | 위치 | 범위 | 메모 |", "|---|---|---|---|---|")


def _section_title(d: DocHeading) -> str:
    """The heading of a document's section, with what its pins are when they are not lines of a LaTeX or Typst source."""
    title = "## %s · `%s` · `%s`" % (md_cell(d.name), d.key, md_cell(d.path))
    if d.view_only:
        return title + " — 보기 전용 PDF(줄 번호 없음)"
    if d.has_element_map:
        return title + " — 그림(요소 지도)"
    if d.renders_in_browser:
        return title + (" — 텍스트(쪽 없음)" if d.text_lines else " — Markdown(쪽 없음)")
    return title + " — 번호는 문단 번호" if d.numbers_paragraphs else title


def _sections_md(docs: Sequence[DocHeading], rows_by_doc: Mapping[str, Sequence[str]]) -> list[str]:
    """The open pins' tables, one section for each document that has any: the served ones in their order, then those
    the run does not serve."""
    out: list[str] = []
    for d in docs:
        rows = rows_by_doc.get(d.key)
        if not rows:
            continue
        out += ["", _section_title(d)]
        built = _built_from(d)
        if built is not None:
            out.append("기준: %s · %s %s" % (built[0], "빌드" if d.builds_from_source else "그림", built[1]))
        out += ["", *TABLE_HEAD, *rows]
    known = {d.key for d in docs}
    for key, rows in rows_by_doc.items():
        if key not in known:
            title = "## 설정에 없는 문서 · `%s` — 이 뷰어의 --doc 목록에 없다. 처리 전에 사용자에게 확인" % md_cell(key)
            out += ["", title, "", *TABLE_HEAD, *rows]
    return out or ["", "열린 핀 없음"]


def pins_md_text(page: PinsMdInput) -> str:
    """The summary an agent reads in one pass. Snippets are deliberately omitted -
    given just a line range, an agent reading the source directly is always cheaper and more accurate.
    Only %s is used as a format specifier - so a single malformed record never kills the whole summary.
    Closed pins are never listed (only counted in the header line) - so pins.md's size doesn't grow as they pile up.

    page.base (docs/handbook/api.md §원격 에이전트 진입점): the base URL the guidance line's close example uses. If None (the default path written
    to disk), it's loopback, as now. GET /pins.md passes the value rewritten to the request Host - only when
    it's a remote base does a "원격: curl ..." line get appended to the guidance paragraph (omitted for
    loopback, since that means the file is already being read locally), and the token-file clause is left out
    (a remote reader cannot reach this machine's file).

    Multiple documents (§Multiple documents): kept as a single sheet, grouped into per-document subsections
    (## name - key - path). With a single document that is not a figure and no open pins under any other document key,
    it keeps the old shape with no subsections.

    A figure pin (with an el) shows its element's «label» before the note, its shared part after it and 요소 잃음
    when the element is lost; while any figure pin is open - one with an el, or a region pin on a figure document -
    the guidance gains FIGURE_GUIDANCE, and those region pins do not count as view-only ones. A figure document's
    section title ends with — 그림(요소 지도) (a view-only PDF's keeps — 보기 전용 PDF(줄 번호 없음)).

    A pin with a suggested edit (docs/adr/0020-suggested-edit-pins.md D3) gets its marker last in the number cell
    (suggest_marker) and SUGGEST_ONLY_NOTE for an empty memo; while any open pin carries one the guidance gains
    SUGGEST_GUIDANCE, the legend SUGGEST_LEGEND, and the `## 제안 문안` section (suggestions_md) follows the open
    tables, before the review section. Without such a pin every byte is as before.

    A verdict pin (docs/superpowers/specs/2026-10-26-verdict-pins.md §pins.md) gets its marker first in the number cell,
    right after the number (verdict_marker: '판정 <key>', '(쪽 전체)' for a whole page's target), and
    VERDICT_ONLY_NOTE for an empty memo; while any open pin carries one the guidance gains verdict_guidance(base) and
    the legend VERDICT_LEGEND, last. One that a newer verdict pin supersedes (facts.superseded_by, ADR-0023) has
    superseded_marker next ('판정 보류 · #16으로 대체됨'), and while any open pin has it the guidance gains
    VERDICT_SUPERSEDED_GUIDANCE and the legend VERDICT_SUPERSEDED_LEGEND, after the verdict ones. The review table shows
    no marker, as it shows no suggestion: agents do not work those pins, and the API answers every pin's verdict.
    Without an open verdict pin every byte is as before, and without a superseded one as it was with only verdicts."""
    rows = page.rows
    loopback_base = "http://127.0.0.1:%d%s" % (page.port, page.root)
    is_remote = page.base is not None and page.base != loopback_base
    base = page.base or loopback_base
    openn = [(r, page.facts[i]) for i, r in enumerate(rows) if state_of(r) is OpenPin]
    reviewn = [(r, page.facts[i]) for i, r in enumerate(rows) if state_of(r) is ReviewPin]

    open_rows = _open_rows(openn, page)
    rows_by_doc: dict[str, list[str]] = {}
    for row in open_rows:
        rows_by_doc.setdefault(row.doc_key, []).append(row.text)
    sectioned = _is_sectioned(page.docs, rows_by_doc)

    out = [
        "# 수정 요청 핀",
        "",
        "원고: `%s`" % page.manuscript,
        "논문: %s · 저장소: %s" % (page.label, page.repo or "(없음)"),
        *(_sectioned_head(page, rows_by_doc) if sectioned else _single_head(page.docs[0])),
        "갱신: %s  ·  열린 핀 %d건  ·  %s닫힌 핀 %d건(뷰어의 '닫힌 핀'에서 확인)"
        % (
            page.updated,
            len(openn),
            "검토 대기 %d건(맨 아래, 처리하지 않는다)  ·  " % len(reviewn) if reviewn else "",
            len(rows) - len(openn) - len(reviewn),
        ),
        requester_line(page.requester, loopback_base),
        "",
        _guidance(page, base, is_remote, open_rows, _regions_of(openn, page.docs)),
        claim_guidance(base),
        token_guidance_line(None if is_remote else page.token_file),
        REPLY_GUIDANCE,
        *_legend(open_rows),
    ]
    if sectioned:
        out += _sections_md(page.docs, rows_by_doc)
    else:
        only = rows_by_doc.get(page.docs[0].key, ["| — | — | 열린 핀 없음 | | |"])
        out += ["", *TABLE_HEAD, *only]
    out += pairs_md([r for r, _ in openn], shown_places(page.pairs))
    out += suggestions_md(openn, base, sectioned)
    out += lag_md(page.pairs.lag if page.pairs is not None else (), base)
    return "\n".join(out + review_md(reviewn, sectioned)) + "\n"
