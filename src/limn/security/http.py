"""The owner's access routes after the shared request guard: GET /api/access and the four member POSTs
(docs/superpowers/specs/2026-11-22-viewer-access-management-design.md §D).

The role rule - only the owner reaches any of them - is access.py's (check_read, check_role); by the time a function
here runs the caller is the owner. What is judged here is the request: its body, whether the instance is managed, and
the refusals the member operations raise, each turned into one HTTPError whose text names a login or a role and never
a path of the state folder. The writes are limn.security.access_service's; each sink first asks require_authority
whether the authority it was handed is the people store's, for this very operation.
"""

import contextlib
from collections.abc import Callable, Generator, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from limn.platform.json_parse import is_list, is_object
from limn.platform.tailnet import TailnetUser
from limn.runtime.config import RunConfig
from limn.security.access_service import (
    AlreadyMember,
    DuplicateTarget,
    FlagNotWritten,
    LastOwner,
    LocksOutOwner,
    NotManagedNow,
    OffPreview,
    PeopleUnusable,
    RoleNotSettable,
    TargetMember,
    TransitionView,
    add_settable,
    apply_managed,
    off_preview,
    remove_settable,
    set_settable_role,
    transition_view,
)
from limn.security.people_parse import PersonRow
from limn.security.values import ManagedAccess, role_value, valid_login
from limn.web.errors import HTTPError

Json = dict[str, object]
CONFIRM_MANAGED = "manage access from the viewer"


class TailnetDirectoryView(NamedTuple):
    """The people the tailnet shows this server who are not members yet: their {login, name, pic?} rows, whether the
    list may be incomplete, and why there is none (reason) when it could not be read."""

    users: tuple[Json, ...]
    partial: bool
    reason: str | None


def tailnet_rows(users: Iterable[TailnetUser], members: frozenset[str]) -> tuple[Json, ...]:
    """The tailnet's people as the screen's {login, name, pic?} rows: only logins a person could hold (valid_login),
    and not those who are members already. The transport reports every login it saw; what counts as a person is
    decided here."""
    rows: list[Json] = []
    for person in users:
        if not valid_login(person.login) or person.login in members:
            continue
        row: Json = {"login": person.login, "name": person.name}
        if person.pic is not None:
            row["pic"] = person.pic
        rows.append(row)
    return tuple(rows)


class AccessFacts(NamedTuple):
    """What access.json says now: the flag (or "unusable" for a file that cannot be used) and its stamp and actor."""

    managed: ManagedAccess
    at: str | None
    by: str | None


@dataclass(frozen=True)
class AccessWiring:
    """What the access routes read and write, bound to one run: its settings, the flag, the member rows (None while
    people.json cannot be used), the tailnet directory (given the logins to leave out), the people store's authority
    scope, the audit sink (action, who, details) and the clock.

    `authorize(authority, operation)` is access.require_authority bound to the people store's scope, with no target: it
    raises invalid_authority unless the authority was minted for exactly this operation on this instance. It is
    injected because the authority's type and its check belong to limn.security.access, which no HTTP module imports;
    the sink still calls it first and cannot be reached without it. `admitted_without_people(authority)` is injected
    for the same reason: it answers access.admitted_without_people for the principal the authority carries - whether
    admission lets this requester in whatever people.json says - which the transition needs and the service must not
    guess from a login. `principal_admitted_without_people(principal)` answers the same question for a read's own
    principal, which the owner's view needs to say, before the press, whether turning management off would shut the
    reader out; a GET carries a principal and no authority, so it cannot go through the other one.
    `warn` takes the text of a failure that stays in the server's log."""

    settings: Callable[[], RunConfig]
    authorize: Callable[[object, str], object]
    admitted_without_people: Callable[[object], bool]
    principal_admitted_without_people: Callable[[object], bool]
    warn: Callable[[str], object]
    facts: Callable[[], AccessFacts]
    rows: Callable[[], list[PersonRow] | None]
    directory: Callable[[frozenset[str]], TailnetDirectoryView]
    audit: Callable[[str, Mapping[str, object], Mapping[str, object]], object]
    now: Callable[[], float]


# ---------------------------------------------------------------- refusals


def _bad_login() -> HTTPError:
    """400 for a login no person could hold."""
    return HTTPError(
        400, "로그인이 올바르지 않습니다 — 공백 없는 계정 이름(예: alice@example.com)을 보내세요.", reason="bad_login"
    )


def _bad_request(what: str) -> HTTPError:
    """400 for a body that is not the shape the route reads; what names the field."""
    return HTTPError(400, "요청 본문의 %s 이(가) 올바르지 않습니다." % what, reason="bad_access_request")


def _role_not_settable(login: object, role: object) -> HTTPError:
    """400 for a role the screen cannot give: owner and agent are made with the command line. The message names the
    login and the role that was refused."""
    return HTTPError(
        400,
        "화면에서는 viewer 와 editor 역할만 줄 수 있습니다(%s 에게 %s) — 소유자·에이전트는 `limn member` 로 만듭니다."
        % (login, role),
        reason="role_not_settable",
    )


def _last_owner(e: LastOwner) -> HTTPError:
    """409 for an edit that would leave the instance with no owner."""
    return HTTPError(
        409,
        "%s 은(는) 마지막 소유자(owner)입니다 — 다른 소유자를 먼저 추가한 뒤에 빼거나 내리세요." % e.login,
        reason="last_owner",
    )


def _people_unreadable() -> HTTPError:
    """403 for a people.json that cannot be used; it names the file, not its place."""
    return HTTPError(
        403,
        "people.json 을 읽을 수 없어 멤버를 바꿀 수 없습니다 — 소유자가 파일을 고쳐야 합니다.",
        reason="people_unreadable",
    )


def _access_unreadable() -> HTTPError:
    """403 for an access.json that cannot be used; it names the file, not its place."""
    return HTTPError(
        403,
        "access.json 을 읽을 수 없어 입장을 확인할 수 없습니다 — 소유자가 파일을 고치거나 지워야 합니다.",
        reason="access_unreadable",
    )


def _write_failed(warn: Callable[[str], object], e: OSError) -> HTTPError:
    """500 for a file that could not be written. The system's text names a path, so it stays in the server's log."""
    warn("warning: access change not written: %s" % e)
    return HTTPError(500, "파일을 쓰지 못했습니다 — 서버 로그를 확인한 뒤 다시 눌러 보세요.", reason="internal")


def _flag_not_written(wiring: AccessWiring, e: FlagNotWritten) -> HTTPError:
    """500 for the half-done transition: the member list was written, access.json was not. Its own reason, because
    what stands differs from a press that wrote nothing - the member rows are in effect for whatever admission the
    unchanged flag runs - and the owner is told exactly that, and that pressing again is safe."""
    wiring.warn("warning: the member list was written but the access flag was not: %s" % e.error)
    return HTTPError(
        500,
        "멤버 목록은 저장되었지만 access.json 을 쓰지 못했습니다 — 접근 관리 설정은 바뀌지 않았습니다. "
        "서버 로그를 확인한 뒤 같은 내용으로 다시 누르면 됩니다.",
        reason="flag_not_written",
    )


# ---------------------------------------------------------------- reads


def _member(row: PersonRow) -> Json:
    """One people.json row as the answer shows it: login, name, role and, when recorded, last_seen."""
    login = row["login"]
    out: Json = {"login": login, "name": row.get("name") or login, "role": role_value(row.get("role"))}
    seen = row.get("last_seen")
    if seen is not None:
        out["last_seen"] = seen
    return out


def _transition(view: TransitionView) -> Json:
    """The transition screen's contents: who gets in today, the rows the owner may check, the rows that stay."""
    return {
        "admitted_today": list(view.admitted_today),
        "settable": [_member(x) for x in view.settable],
        "fixed": [dict(_member(x.row), admitted_today=x.admitted_today) for x in view.fixed],
    }


def _off(preview: OffPreview) -> Json:
    """The off direction's preview: who gets in now, who gets in after, whether "after" is everyone a header
    identifies (so the empty `admitted_after` is not read as "nobody"), the two differences, and whether the press
    would shut the reader out."""
    return {
        "admitted_now": list(preview.admitted_now),
        "admitted_after": list(preview.admitted_after),
        "after_everyone": preview.after_everyone,
        "newly_admitted": list(preview.newly_admitted),
        "no_longer_admitted": list(preview.no_longer_admitted),
        "locks_out_requester": preview.locks_out_requester,
    }


def access_view(wiring: AccessWiring, requester: str, principal: object) -> Json:
    """GET /api/access: the flag with its stamp, whether turning it off would admit everyone (neither --allow nor
    --members-only: a set that cannot be listed), the run's arguments, the member rows, the transition screen while the
    instance is not managed, what turning management off would do while it is (`off_preview`, judged for `requester` -
    the owner reading - through the same rule that would refuse the press; never in a home, where it cannot be turned
    off), and the tailnet's people who are not
    members. 403 access_unreadable or people_unreadable while either file cannot be used. Reads only."""
    facts, rows, config = wiring.facts(), wiring.rows(), wiring.settings()
    if facts.managed == "unusable":
        raise _access_unreadable()
    if rows is None:
        raise _people_unreadable()
    managed = facts.managed == "managed"
    members_only = config.access.members_only
    out: Json = {"managed": managed}
    if facts.at is not None:
        out["managed_at"] = facts.at
    if facts.by is not None:
        out["managed_by"] = facts.by
    out["unmanaged_admits_everyone"] = not config.allow and not members_only
    out["args"] = {"allow": sorted(config.allow), "members_only": members_only}
    out["members"] = [_member(x) for x in rows]
    if managed and config.home is None:
        out["off_preview"] = _off(
            off_preview(
                config.allow,
                members_only,
                rows,
                requester,
                admitted_without_people=wiring.principal_admitted_without_people(principal),
            )
        )
    else:
        out["transition"] = _transition(transition_view(config.allow, members_only, rows))
    directory = wiring.directory(frozenset(x["login"] for x in rows))
    tailnet: Json = {"users": list(directory.users), "partial": directory.partial}
    if directory.reason is not None:
        tailnet["reason"] = directory.reason
    out["tailnet"] = tailnet
    return out


# ---------------------------------------------------------------- writes


def _authorize(wiring: AccessWiring, authority: Mapping[str, object], operation: str) -> None:
    """The authority must be the people store's, for this operation (invalid_authority otherwise)."""
    wiring.authorize(authority, operation)


def _unmanaged(flag: ManagedAccess) -> HTTPError:
    """The refusal of a member change for a flag that is not on: 403 access_unreadable for a file that cannot be used,
    409 not_managed while the flag is off. The same answer wherever the flag was read."""
    if flag == "unusable":
        return _access_unreadable()
    return HTTPError(409, "접근 관리를 먼저 켜세요 — 지금은 멤버 목록이 입장을 정하지 않습니다.", reason="not_managed")


def _audit_for(wiring: AccessWiring, authority: Mapping[str, object]) -> Callable[[str, Json], object]:
    """The people store's audit sink for the owner this authority names: each line is recorded through "http"."""
    by = dict(authority)
    return lambda action, details: wiring.audit(action, by, details)


def _login_of(body: Mapping[str, object]) -> str:
    """The body's login, or 400 bad_login."""
    login = body.get("login")
    if type(login) is not str or not valid_login(login):
        raise _bad_login()
    return login


def _role_of(body: Mapping[str, object], login: str) -> str:
    """The body's role as text, or 400 role_not_settable when it is none. Which roles a screen may give is the
    service's rule (add_settable, set_settable_role)."""
    role = body.get("role")
    if type(role) is not str:
        raise _role_not_settable(login, role)
    return role


@dataclass(frozen=True)
class MemberDesk:
    """The three changes of one member, for whoever has already settled that the owner who asks may make them: the viewer
    by the authority of the request, a home by the role of the person (limn.home.people_application). folder holds
    people.json, flag says what access.json does, audit records a change as the owner's (action, details), and warn takes
    the text of a failure that stays in the server's log."""

    folder: Path
    flag: Callable[[], ManagedAccess]
    audit: Callable[[str, Json], object]
    warn: Callable[[str], object]

    def _require_managed(self) -> None:
        """A member change needs the flag on. This is the early check, for the better message: it reads the flag before
        the body, so a request on an unmanaged instance is answered without touching the member list. It does not decide
        - between it and the write the flag can change - which is why the write's own transaction reads the flag again
        under the people lock (access_service.NotManagedNow) and that read is the one that governs."""
        flag = self.flag()
        if flag != "managed":
            raise _unmanaged(flag)

    @contextlib.contextmanager
    def _refusals(self) -> Generator[None, None, None]:
        """What the member operations raise, as the answers they are given."""
        try:
            yield
        except NotManagedNow as e:
            raise _unmanaged(e.flag) from None
        except RoleNotSettable as e:
            raise _role_not_settable(e.login, e.role) from None
        except AlreadyMember as e:
            raise HTTPError(
                409, "이미 멤버입니다: %s — 역할은 바꾸기로 고치세요." % e.login, reason="already_member"
            ) from None
        except LastOwner as e:
            raise _last_owner(e) from None
        except PeopleUnusable:
            raise _people_unreadable() from None
        except OSError as e:
            raise _write_failed(self.warn, e) from None

    def add(self, body: Mapping[str, object]) -> Json:
        """{login, role, name?}: adds a member -> {ok, member}. 409 already_member."""
        self._require_managed()
        login = _login_of(body)
        role = _role_of(body, login)
        name = body.get("name")
        if name is not None and type(name) is not str:
            raise _bad_request("name")
        with self._refusals():
            return {"ok": True, "member": _member(add_settable(self.folder, login, role, name, self.audit))}

    def give_role(self, body: Mapping[str, object]) -> Json:
        """{login, role}: changes a member's role -> {ok, member}. 409 not_a_member for a login that is not a member (the
        requested state is unreachable), last_owner when it would demote the only owner."""
        self._require_managed()
        login = _login_of(body)
        role = _role_of(body, login)
        with self._refusals():
            entry = set_settable_role(self.folder, login, role, self.audit)
        if entry is None:
            raise HTTPError(409, "멤버가 아닙니다: %s — 먼저 들이세요." % login, reason="not_a_member")
        return {"ok": True, "member": _member(entry)}

    def remove(self, body: Mapping[str, object]) -> Json:
        """{login}: removes a member -> {ok, member}; member is null when the login was not a member (the end state
        already holds, so it is a 200). 409 last_owner when it would remove the only owner."""
        self._require_managed()
        login = _login_of(body)
        with self._refusals():
            entry = remove_settable(self.folder, login, self.audit)
        return {"ok": True, "member": None if entry is None else _member(entry)}


def _desk(wiring: AccessWiring, authority: Mapping[str, object], operation: str) -> MemberDesk:
    """The member changes for the owner this authority names, once it is the people store's for this operation."""
    _authorize(wiring, authority, operation)
    audit = _audit_for(wiring, authority)
    return MemberDesk(wiring.settings().access_dir, lambda: wiring.facts().managed, audit, wiring.warn)


def member_add(wiring: AccessWiring, authority: Mapping[str, object], body: Mapping[str, object]) -> Json:
    """POST /api/members/add (MemberDesk.add)."""
    return _desk(wiring, authority, "member-add").add(body)


def member_role(wiring: AccessWiring, authority: Mapping[str, object], body: Mapping[str, object]) -> Json:
    """POST /api/members/role (MemberDesk.give_role)."""
    return _desk(wiring, authority, "member-role").give_role(body)


def member_remove(wiring: AccessWiring, authority: Mapping[str, object], body: Mapping[str, object]) -> Json:
    """POST /api/members/remove (MemberDesk.remove)."""
    return _desk(wiring, authority, "member-remove").remove(body)


def _targets(body: Mapping[str, object], managed: bool) -> list[TargetMember] | None:
    """The checked lines of the transition screen, parsed. Without `members`, turning the flag off passes None: leave
    the viewer/editor rows as they are, decided inside the transaction from the rows it reads (nothing is read here, so
    no member added meanwhile is lost). Turning it on needs the list, since it is what the owner approved."""
    members = body.get("members")
    if members is None and not managed:
        return None
    if not is_list(members):
        raise _bad_request("members")
    targets: list[TargetMember] = []
    for item in members:
        fields = item if is_object(item) else {}
        login, role = fields.get("login"), fields.get("role")
        if type(login) is not str or type(role) is not str:
            raise _bad_request("members")
        if not valid_login(login):
            raise _bad_login()
        targets.append(TargetMember(login, role))
    return targets


def set_managed(wiring: AccessWiring, authority: Mapping[str, object], body: Mapping[str, object]) -> Json:
    """POST /api/access/managed {managed, members?, confirm}: makes the viewer/editor rows the checked list and sets the
    flag, under one lock (access_service.apply_managed) -> {ok, managed, added, removed, changed, kept,
    newly_admitted}. 400 confirm_required, bad_access_request, bad_login, role_not_settable; 409 locks_out_owner when
    the requester would be shut out, last_owner; 403 people_unreadable; 500 flag_not_written when the member list was
    written and the flag was not, which says so rather than reporting a bare failure."""
    _authorize(wiring, authority, "access-managed")
    if body.get("confirm") != CONFIRM_MANAGED:
        raise HTTPError(
            400,
            '접근 관리를 바꾸려면 본문에 {"confirm": "%s"} 를 보내세요.' % CONFIRM_MANAGED,
            reason="confirm_required",
        )
    managed = body.get("managed")
    if type(managed) is not bool:
        raise _bad_request("managed")
    targets = _targets(body, managed)
    config = wiring.settings()
    if config.home is not None and not managed:
        raise HTTPError(
            409,
            "이 서버는 명단에 있는 사람만 들어옵니다 — 접근 관리를 끌 수 없습니다.",
            reason="always_managed",
        )
    try:
        result = apply_managed(
            config.access_dir,
            targets,
            dict(authority),
            managed,
            wiring.now(),
            _audit_for(wiring, authority),
            allow=config.allow,
            members_only=config.access.members_only,
            admitted_without_people=wiring.admitted_without_people(authority),
        )
    except DuplicateTarget:
        raise _bad_request("members") from None
    except RoleNotSettable as e:
        raise _role_not_settable(e.login, e.role) from None
    except LocksOutOwner as e:
        raise HTTPError(
            409,
            "이 목록에는 요청한 소유자 %s 이(가) 없어 곧바로 쫓겨납니다 — 본인을 목록에 두세요." % e.login,
            reason="locks_out_owner",
        ) from None
    except LastOwner as e:
        raise _last_owner(e) from None
    except PeopleUnusable:
        raise _people_unreadable() from None
    except FlagNotWritten as e:
        raise _flag_not_written(wiring, e) from None
    except OSError as e:
        raise _write_failed(wiring.warn, e) from None
    return {
        "ok": True,
        "managed": result.managed,
        "added": list(result.added),
        "removed": list(result.removed),
        "changed": list(result.changed),
        "kept": list(result.kept),
        "newly_admitted": list(result.newly_admitted),
    }
