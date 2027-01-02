"""Revision route responses and refusals at the feature HTTP boundary."""

import hashlib
from collections.abc import Mapping
from typing import NoReturn

from limn.platform.images import ASSET_CACHE, ASSET_TYPES, AssetTooLarge, asset_suffix, image_error
from limn.revisions.comparison import BuildFailure, FontsMissing
from limn.revisions.image_service import Image, ImageRead, MissingImage
from limn.revisions.pathspec_service import HISTORY_PATHS_MAX
from limn.revisions.refusal_values import (
    AllSlotsBusy,
    BaseAfterHead,
    BaseTooOld,
    CommitNotRecent,
    DiffFailed,
    DiffRefusal,
    DiffUnavailable,
    DocumentBusy,
    EmptyRange,
    FailureKind,
    HistoryDamaged,
    HistoryNotFetched,
    HistoryTooSlow,
    HistoryUnread,
    LuaNeeded,
    NoHistory,
    NoMergeBase,
    NoParent,
    NotInRepo,
    PinNotInDoc,
    RangeRefusal,
    RepositoryUnreadable,
    RevisionNotReady,
    RevisionPdfMissing,
    RevisionRefusal,
    StepFailed,
    TooManyFiles,
    UnsafeCache,
)
from limn.revisions.scope import ScopeMismatch, ScopeRefusal, ScopeUnreadable, ScopeUnwritable, UnsafePath
from limn.web.asset import asset_refusal
from limn.web.errors import HTTPError
from limn.web.reply import Reply

# Why git did not list the history a commit was asked for in (limn.revisions.refusal_values.HistoryUnread) -> Korean
# text. The request is refused as diff_unreadable, like any read git could not answer; the reason of its own is GET
# /api/revisions'.
UNREAD_TEXTS: Mapping[type[HistoryUnread], str] = {
    RepositoryUnreadable: "Git이 원고 저장소를 열지 못해 변경사항을 볼 수 없습니다.",
    HistoryDamaged: "원고 저장소의 Git 이력이 손상되어 변경사항을 볼 수 없습니다.",
    HistoryNotFetched: "부분 클론이라 지난 커밋의 폴더가 없어 변경사항을 볼 수 없습니다.",
    HistoryTooSlow: "Git 이력을 제시간에 읽지 못했습니다.",
}


def revision_refused(result: RevisionRefusal | ScopeRefusal) -> NoReturn:
    """The HTTP answer to every refusal of the revision routes (GET /api/revision-diff|-build|-pdf, POST
    /api/revision-build), with the statuses and bodies of the agent contract; a pin-scoping refusal through
    SCOPE_REJECTIONS."""
    match result:
        case TooManyFiles():  # before NoHistory, which it is
            raise HTTPError(
                404,
                "이 문서는 이력 파일이 %d개를 넘어 원고 변경사항을 볼 수 없습니다." % HISTORY_PATHS_MAX,
                reason="too_many_files",
            )
        case HistoryUnread():  # before NoHistory too
            raise HTTPError(404, UNREAD_TEXTS[type(result)], reason="diff_unreadable")
        case NoHistory():
            raise HTTPError(404, "이 문서는 원고 변경사항을 볼 수 없습니다.", reason="no_history")
        case CommitNotRecent():
            raise HTTPError(404, "현재 문서의 최근 커밋이 아닙니다.", reason="commit_not_recent")
        case DiffFailed():
            raise HTTPError(404, "변경사항을 읽지 못했습니다.", reason="diff_unreadable")
        case DiffUnavailable():
            raise HTTPError(503, "변경사항을 읽지 못했습니다.", reason="diff_unreadable")
        case NotInRepo():
            raise HTTPError(400, "Git 저장소 안의 문서 빌드 루트가 필요합니다.", reason="not_in_repo")
        case NoParent():
            raise HTTPError(422, "첫 커밋은 이전 원고가 없어 비교 PDF를 만들 수 없습니다.", reason="no_parent")
        case AllSlotsBusy():
            raise HTTPError(409, "다른 비교 PDF를 만드는 중입니다. 잠시 뒤 다시 시도하세요.", reason="busy")
        case DocumentBusy():
            raise HTTPError(409, "이 문서의 비교 PDF를 만드는 중입니다.", reason="busy")
        case UnsafeCache():
            raise HTTPError(503, "비교 캐시 경로가 올바르지 않습니다.", reason="unsafe_cache")
        case RevisionNotReady():
            raise HTTPError(404, "해당 비교 PDF가 아직 없거나 만료됐습니다.", reason="revision_not_ready")
        case RevisionPdfMissing():
            raise HTTPError(404, "해당 비교 PDF가 없습니다.", reason="revision_pdf_missing")
        case PinNotInDoc() | ScopeUnreadable() | ScopeMismatch() | UnsafePath() | ScopeUnwritable():
            raise scope_http_error(result)


# A range's own refusals (issue #188, limn.revisions.refusal_values.RangeRefusal) -> (HTTP status, Korean text, API
# reason). A table beside SCOPE_REJECTIONS, read by range_http_error; the text is contract like every error text.
RANGE_REJECTIONS: dict[type[RangeRefusal], tuple[int, str, str]] = {
    BaseAfterHead: (422, "비교 기준 커밋이 대상 커밋보다 새롭습니다.", "base_after_head"),
    NoMergeBase: (422, "두 커밋에 공통 조상이 없어 비교할 수 없습니다.", "no_merge_base"),
    EmptyRange: (422, "기준과 대상이 같은 커밋이라 비교 PDF를 만들 수 없습니다.", "empty_range"),
    BaseTooOld: (404, "비교 기준 커밋이 이 문서의 최근 500개 커밋보다 오래됐습니다.", "base_too_old"),
}


def range_http_error(e: RangeRefusal) -> HTTPError:
    """The HTTP form of a range's own refusal, from RANGE_REJECTIONS."""
    code, msg, reason = RANGE_REJECTIONS[type(e)]
    return HTTPError(code, msg, reason=reason)


def revision_answer(result: dict[str, object] | RevisionRefusal | RangeRefusal) -> dict[str, object]:
    """A revision route's JSON body (the history, the source diff, or a comparison build's status), or its refusal's
    answer: a range's own through RANGE_REJECTIONS, every other through revision_refused."""
    if isinstance(result, dict):
        return result
    if isinstance(result, BaseAfterHead | NoMergeBase | EmptyRange | BaseTooOld):
        raise range_http_error(result)
    revision_refused(result)


def revision_start_answer(result: dict[str, object] | RevisionRefusal | RangeRefusal) -> tuple[dict[str, object], int]:
    """POST /api/revision-build: the comparison build's status with 202 while it is running (just started or already
    under way), 200 once it has an answer (ready or failed); a refusal through revision_refused."""
    body = revision_answer(result)
    return body, 202 if body["state"] == "running" else 200


def revision_pdf_answer(result: bytes | RevisionRefusal | RangeRefusal) -> bytes:
    """GET /api/revision-pdf: the comparison PDF's bytes, or its refusal's answer (a range's own through
    RANGE_REJECTIONS)."""
    if isinstance(result, bytes):
        return result
    if isinstance(result, BaseAfterHead | NoMergeBase | EmptyRange | BaseTooOld):
        raise range_http_error(result)
    revision_refused(result)


# A failed step of a comparison build (limn.revisions.refusal_values.StepFailed.kind) -> (message, API reason) its
# "error" status carries (api.md §변경 보기와 비교 PDF). These never become an HTTP status of their own: the build runs in the
# background and GET /api/revision-build reports the stored status. tests check that every kind has its row.
REVISION_FAILURES: dict[FailureKind, tuple[str, str]] = {
    "tool_start": ("비교 PDF 실행 도구를 시작하지 못했습니다.", "tool_unavailable"),
    "timeout": ("비교 PDF 실행 시간이 초과됐습니다.", "timeout"),
    "size": ("비교 입력 또는 실행 로그가 크기 제한을 넘었습니다.", "size_limit"),
    "snapshot_read": ("Git 원고 사본을 읽지 못했습니다.", "snapshot_failed"),
    "unsafe_snapshot": ("사본에 허용되지 않는 경로·심링크·하위 저장소가 있습니다.", "unsafe_snapshot"),
    "snapshot_size": ("원고 사본이 파일 수·크기 제한을 넘었습니다.", "size_limit"),
    "snapshot_timeout": ("Git 사본 생성 시간이 초과됐습니다.", "timeout"),
    "snapshot_blob": ("Git 원고 파일을 읽지 못했습니다.", "snapshot_failed"),
    "missing_main": ("해당 커밋에 현재 메인 원고 경로가 없습니다. 소스 변경사항을 확인하세요.", "missing_main"),
    "sandbox_tools": ("비교 PDF에는 bwrap, latexdiff, latexmk가 필요합니다.", "tool_unavailable"),
    "sandbox_system": ("비교 PDF 도구는 /usr 아래의 시스템 설치를 사용해야 합니다.", "tool_unavailable"),
    "diff_failed": (
        "latexdiff가 원고를 비교하지 못했습니다. 누락된 포함 파일 또는 실행 격리 설정을 확인하세요.",
        "diff_failed",
    ),
    "compile_failed": (
        "비교 PDF 컴파일에 실패했습니다. 이 뷰어는 pdfLaTeX와 XeLaTeX를 사용합니다. 소스 변경사항을 확인하세요.",
        "compile_failed",
    ),
    "invalid_pdf": ("비교 PDF 결과가 올바르지 않습니다.", "invalid_pdf"),
}


FONTS_MISSING = "비교 PDF에 쓸 글꼴이 서버에 없습니다: %s. 서버에 글꼴을 설치하거나 소스 변경사항을 확인하세요."
FONTS_SHOWN = 3  # names in the text; a longer list ends in an ellipsis
LUA_NEEDED = (
    "이 원고는 LuaLaTeX로만 조판됩니다. 비교 PDF는 pdfLaTeX와 XeLaTeX만 사용합니다. 소스 변경사항을 확인하세요."
)


def revision_failure_text(failure: BuildFailure) -> tuple[str, str]:
    """(message, API reason) a failed comparison build records: a step's from REVISION_FAILURES, a missing
    font by its name, a pin-scoping refusal's from SCOPE_REJECTIONS (the same text its HTTP answer has)."""
    match failure:
        case StepFailed(kind=kind):
            return REVISION_FAILURES[kind]
        case FontsMissing(fonts=fonts):
            more = ", …" if len(fonts) > FONTS_SHOWN else ""
            return FONTS_MISSING % (", ".join(fonts[:FONTS_SHOWN]) + more), "compile_failed"
        case LuaNeeded():
            return LUA_NEEDED, "compile_failed"
        case PinNotInDoc() | ScopeUnreadable() | ScopeMismatch() | UnsafePath() | ScopeUnwritable():
            _, msg, reason = SCOPE_REJECTIONS[type(failure)]
            return msg, reason


SCOPE_REJECTIONS: dict[type[ScopeRefusal], tuple[int, str, str]] = {
    PinNotInDoc: (404, "이 문서의 핀이 아닙니다.", "pin_not_in_doc"),
    ScopeUnreadable: (422, "이 핀의 변경만 골라 적용하지 못했습니다.", "scope_failed"),
    ScopeMismatch: (422, "이 핀의 변경을 커밋에서 다시 찾지 못했습니다.", "scope_failed"),
    UnsafePath: (422, "사본에 허용되지 않는 경로가 있습니다.", "unsafe_snapshot"),
    ScopeUnwritable: (422, "이 핀의 변경만 넣은 사본을 쓰지 못했습니다.", "scope_failed"),
}


def scope_http_error(e: ScopeRefusal) -> HTTPError:
    """The HTTP form of a pin-scoping refusal, from SCOPE_REJECTIONS."""
    code, msg, reason = SCOPE_REJECTIONS[type(e)]
    return HTTPError(code, msg, reason=reason)


def image_answer(result: ImageRead | DiffRefusal | RangeRefusal) -> Reply:
    """Use the tree image checks and policy for every authorized historical blob."""
    match result:
        case Image(path, data):
            suffix = asset_suffix(path)
            if suffix is None:
                raise HTTPError(400, "그림 경로가 올바르지 않습니다.", reason="bad_asset_path")
            error = image_error(data, suffix)
            if error is not None:
                raise asset_refusal(path, error)
            tag = '"%s"' % hashlib.blake2b(data, digest_size=12).hexdigest()
            return Reply(200, data, ASSET_TYPES[suffix], ASSET_CACHE, tag)
        case AssetTooLarge():
            raise asset_refusal("", result)
        case MissingImage():
            raise HTTPError(404, "해당 판에 그림이 없습니다.", reason="file_not_found")
        case BaseAfterHead() | NoMergeBase() | EmptyRange() | BaseTooOld():
            raise range_http_error(result)
        case NoHistory() | CommitNotRecent() | DiffFailed() | DiffUnavailable() | PinNotInDoc():
            revision_refused(result)
