"""People: <state>/people.json and the @-tag candidates (docs/handbook/api.md §@태그·사람·이벤트).

people.json = people recorded after an authorized changing POST in this viewer {login,name,pic,first_seen,last_seen}
plus the role `limn member` sets. Local/agent is never recorded. The file is written to a temp file under a lock and
then os.replace'd (atomic) - readers only ever see the old file or the new one.

What lives here: the stored text of people.json (people_text; its rows are limn.security.people_parse's), its
read (load_people: the rows, or PeopleUnreadable for a file that exists but cannot be used - fail closed, never "no
one"), the warning about such a file (UnreadableWarning), the running server's write (record_person, through a
PeopleBook; never over an unusable file, and never creating a row while the instance's access flag says the file
decides who is admitted), the @-tag candidates made from people.json rows and the pins
(known_people, pure) and their order and roles as GET /api/people lists them (candidates, pure).

The module knows no run arguments, no HTTP and no server. The collaboration directory binds the file path, process
lock, last-written memo, clock, and the rule that tells an agent from a person.
"""

from __future__ import annotations

import json
import sys
import threading
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TypeAlias, TypeVar, final

from limn.platform.files import atomic_write, store_lock, text_if_there
from limn.platform.text import is_text
from limn.runtime.paths import PEOPLE_FILE as PEOPLE_FILE
from limn.security.people_parse import PersonRow, is_shown, people_rows
from limn.security.readers_store import forget_people
from limn.security.values import LOGIN_MAX, NAME_MAX, ROLES, is_role, role_value, valid_login

# One person GET /api/people and the @-tags know: {login, name, pic?, last_seen?}, and their role once it is looked up.
Candidate: TypeAlias = dict[str, str]
# (people.json path, login) -> (name, pic, epoch last written): the running server's memo of what it last wrote.
SeenMemo: TypeAlias = dict[tuple[str, str], tuple[str, str | None, float]]

# Where a membership change is recorded: (action, details). The CLI's and the server's audit sinks both fit.
PeopleAudit: TypeAlias = Callable[[str, dict[str, object]], object]
T = TypeVar("T")

# Coalesce identical profile updates across real changing POSTs, never across visits.
PEOPLE_TOUCH_S = 600


_loads: Callable[[str], object] = json.loads


@final
@dataclass(frozen=True)
class PeopleUnreadable:
    """people.json exists but cannot be used: it cannot be read, is not UTF-8 JSON (truncated, empty, invalid), or is
    not a Limn people file ({"people": [...]}). `reason` names the file and why, as the server's warning and the CLI's
    refusal show it. While this holds nothing may rewrite the file - the roles in it, the owner's too, would be lost -
    and no one gets a role or a membership from it (limn.security.access.person_role, is_member)."""

    reason: str


def load_people(path: Path) -> list[PersonRow] | PeopleUnreadable:
    """The rows of the people.json at path (limn.security.people_parse); [] when the file does not exist (nobody recorded
    yet); PeopleUnreadable when it exists but cannot be used - it cannot be read (a link to a file that is away
    included), is not UTF-8 JSON, is nested past the parser's depth, or is not a people file. An entry that names
    nobody is left out; only a file that is not a people file as a whole is unreadable."""
    try:
        text = text_if_there(path)
        if text is None:
            return []
        rows = people_rows(_loads(text))
    # UnicodeDecodeError and JSONDecodeError are ValueErrors; a document nested past the parser's depth raises
    # RecursionError, which is neither (limn.platform.tailnet reads a status body the same way).
    except (OSError, ValueError, RecursionError) as e:
        return PeopleUnreadable("cannot read %s: %s" % (path, e))
    return PeopleUnreadable("%s is not a Limn people file" % path) if rows is None else rows


class UnreadableWarning:
    """The stderr warning about an unusable people.json, printed once per breakage: the first read that finds a file
    unusable warns, later ones stay quiet, and a good read re-arms it so a new breakage warns again. The running
    server owns one for the process and hands it to every reader (the role lookup and record_person), so a visit and
    a role check of the same breakage print one line between them. Thread-safe."""

    def __init__(self) -> None:
        """No file is known to be broken yet."""
        self._lock: threading.Lock = threading.Lock()
        self._broken: set[str] = set()

    def note(self, path: Path, read: list[PersonRow] | PeopleUnreadable) -> None:
        """Record what a read of path gave: warn for PeopleUnreadable unless this breakage was warned about already;
        forget the breakage after a good read."""
        key = str(path)
        with self._lock:
            if not isinstance(read, PeopleUnreadable):
                self._broken.discard(key)
                return
            if key in self._broken:
                return
            self._broken.add(key)
        print(
            "warning: %s - every person gets the viewer role, --members-only admits no one from it, and no visit is "
            "recorded until it is fixed" % read.reason,
            file=sys.stderr,
        )


def people_text(rows: list[PersonRow]) -> str:
    """The stored text of people.json for rows: {"version": 1, "people": rows} sorted by login, one-space indent,
    non-ASCII kept, ending in a newline. Sorts rows in place (callers pass the list they are about to write). A field
    this version does not read may hold what UTF-8 cannot (limn.platform.text.is_text): the text is then all ASCII,
    which says the same."""
    rows.sort(key=lambda x: x["login"])
    document = {"version": 1, "people": rows}
    text = json.dumps(document, ensure_ascii=False, indent=1) + "\n"
    return text if is_text(text) else json.dumps(document, indent=1) + "\n"


@dataclass(frozen=True)
class PeopleBook:
    """The running server's people.json: the state directory it lives in, the process's thread lock, its memo of what
    it last wrote and its unreadable-file warning. The composition root makes the lock, the memo and the warning once;
    a book value is cheap per call."""

    state: Path
    lock: threading.Lock
    seen: SeenMemo
    warning: UnreadableWarning

    @property
    def path(self) -> Path:
        """people.json in the state directory."""
        return self.state / PEOPLE_FILE


def record_person(
    book: PeopleBook,
    actor: Mapping[str, str],
    now: float,
    role: str | None,
    default_role: str,
    row_admits: Callable[[str], bool],
) -> bool:
    """Records a person into people.json (only written for a new person, a name/picture change, or when last_seen is
    stale past PEOPLE_TOUCH_S or lies ahead of now: the clock was set back). The caller has already left out
    local/agent actors and actors without a login. The request continues even if the write fails (only a warning).
    Returns True if it wrote.

    A person's `role` (set with `limn member`) is kept as-is. A person seen for the first time gets no role field (=
    default_role) unless `role` is given and differs from it (the local owner is recorded as owner). The file is
    re-read under the thread lock and the cross-process lock (.people.lock), since `limn member` may have just
    changed it. first_seen/last_seen are the local wall-clock strings of `now`.

    `row_admits` says whether a row is what lets a login in (access.row_admits), asked under the lock next to the rows
    this write replaces; the composition root passes it in - this module never reads access.json. While it is, an
    existing row is updated and no row is created: on a managed instance and under --members-only a row *is* the
    membership, so creating one would readmit someone the owner has just removed (whose request was still running),
    with no role field, which reads as default_role. Nothing is lost by not creating it: such a login cannot be
    admitted without a row, so the only row this would create is that race's. An unusable flag creates none either -
    it fails closed everywhere else - and under --auth local with the flag on the local owner then gets no row, which
    is safer than listing a login a header could later use. That outcome is memoised like a write, so the next
    changing POST of the same login inside PEOPLE_TOUCH_S takes no cross-process lock: under --auth local with the
    flag on this path is every POST the local owner makes. The memo can go stale - the flag may be switched off, or the name change - and the cost is bounded
    and cosmetic: admission for such a login does not depend on the row, so at worst a last_seen update, or the
    creation of the row once management is off, waits PEOPLE_TOUCH_S.

    A file that exists but cannot be used (PeopleUnreadable) is never rewritten - that would replace every role in it
    with this one visitor: nothing is written or memoised, book.warning warns once, and the result is False."""
    login = actor["login"]
    name, pic = actor.get("name") or login, actor.get("pic")
    key = (str(book.path), login)
    seen = book.seen.get(key)
    if seen and seen[0] == name and seen[1] == pic and 0 <= now - seen[2] < PEOPLE_TOUCH_S:
        return False
    with book.lock:
        try:
            with store_lock(book.state, "people"):
                rows = load_people(book.path)  # re-read under the lock - `limn member` may have just changed it
                book.warning.note(book.path, rows)
                if isinstance(rows, PeopleUnreadable):
                    return False
                stamp = datetime.fromtimestamp(now).astimezone().strftime("%Y-%m-%d %H:%M:%S")
                cur = next((x for x in rows if x["login"] == login), None)
                if cur is None:
                    if row_admits(login):  # a row would be a membership; see the docstring
                        book.seen[key] = (name, pic, now)  # memoised: nothing to write for PEOPLE_TOUCH_S
                        return False
                    cur = PersonRow(login=login, first_seen=stamp)
                    if role and role != default_role:
                        cur["role"] = role
                    rows.append(cur)
                cur["name"] = name
                if pic:
                    cur["pic"] = pic
                cur["last_seen"] = stamp
                atomic_write(book.path, people_text(rows), mode=0o600)
        except OSError as e:
            print("warning: failed to write people.json: %s" % e, file=sys.stderr)
            return False
        book.seen[key] = (name, pic, now)
    return True


@dataclass(frozen=True)
class MemberChange:
    """One membership change as its audit line records it: the action name and its details."""

    action: str
    details: dict[str, object]


class LastOwner(Exception):
    """Raised by remove_member and set_member_role when the edit would leave the instance without an owner. Raised,
    never returned, so a caller that forgets to look cannot lose the protection. `login` is the owner it protects."""

    login: str

    def __init__(self, login: str) -> None:
        """Remember the last owner's login."""
        super().__init__(login)
        self.login = login


class PeopleUnusable(ValueError):
    """people.json exists but cannot be used (people_transaction refuses to rewrite it). A ValueError, so the CLI's
    handling is unchanged; the HTTP route catches this one and nothing broader. The text names the file and why."""


class AlreadyMember(ValueError):
    """Raised by add_member when the login already has a row. A ValueError, so every caller that handles one keeps
    working; a caller that can tell people apart (the HTTP route) catches this one. `login` is the existing member."""

    login: str

    def __init__(self, login: str) -> None:
        """Remember the login, and say what the CLI says."""
        super().__init__("%s is already a member - change the role with `limn member role`" % login)
        self.login = login


def row_login(row: PersonRow) -> str:
    """The login of a people.json row."""
    return row["login"]


def _is_owner(row: PersonRow) -> bool:
    """Does the people.json row hold the owner role (a missing role is the default role, an unknown one a viewer)?"""
    return role_value(row.get("role")) == "owner"


def current_owner(path: Path, login: str) -> bool:
    """Revalidate a delegated operation against one unambiguous, current owner row."""
    rows = load_people(path)
    if type(rows) is PeopleUnreadable:
        return False
    matches = [row for row in rows if row_login(row) == login]
    return len(matches) == 1 and _is_owner(matches[0])


def deciding_rows(rows: Iterable[PersonRow]) -> dict[str, PersonRow]:
    """{login: the row that says what they may do}. A file edited by hand may hold several rows of one login; every
    reader goes by the last (limn.security.access.roles_of), so an edit judges by it too."""
    return {row_login(x): x for x in rows}


def _owners(rows: Iterable[PersonRow]) -> list[str]:
    """The logins that are owners, each once, in the order of their first rows."""
    return [login for login, row in deciding_rows(rows).items() if _is_owner(row)]


def _guard_last_owner(rows: list[PersonRow], login: str) -> None:
    """Raises LastOwner for login when they are the only owner in rows."""
    if _owners(rows) == [login]:
        raise LastOwner(login)


def add_member(rows: list[PersonRow], login: str, role: str, name: str | None) -> tuple[PersonRow, MemberChange]:
    """Appends login to rows with role (name defaults to the part of the login before @) -> the new entry and its
    `member_added` {login, role} change. Edits rows in place and takes no lock - people_transaction holds it. Raises
    ValueError for an invalid login or role, or a login already in rows."""
    if not valid_login(login):
        raise ValueError(
            "invalid login %r (non-empty, no spaces, at most %d characters, not 'local' or 'agent:...')"
            % (login, LOGIN_MAX)
        )
    if not is_role(role):
        raise ValueError("role must be one of %s: %r" % (", ".join(ROLES), role))
    shown = " ".join((name or login.split("@")[0]).split())[:NAME_MAX] or login
    if any(x["login"] == login for x in rows):
        raise AlreadyMember(login)
    entry: PersonRow = {"login": login, "name": shown, "role": role}
    rows.append(entry)
    return entry, MemberChange("member_added", {"login": login, "role": role})


def set_member_role(rows: list[PersonRow], login: str, role: str) -> tuple[PersonRow | None, MemberChange | None]:
    """Sets login's role in every row they have -> the entry that decides (deciding_rows), or None if login is not in
    rows. The change is `member_role` {login, role, previous_role}, or None when the effective role stays the same (the
    field is still written). Edits rows in place and takes no lock. Raises ValueError for an unknown role and LastOwner
    when login is the only owner and role is not owner."""
    if not is_role(role):
        raise ValueError("role must be one of %s: %r" % (", ".join(ROLES), role))
    hit = deciding_rows(rows).get(login)
    if hit is None:
        return None, None
    before = role_value(hit.get("role"))
    if role != "owner":
        _guard_last_owner(rows, login)
    for row in rows:
        if row_login(row) == login:
            row["role"] = role
    if before == role:
        return hit, None
    return hit, MemberChange("member_role", {"login": login, "role": role, "previous_role": before})


def remove_member(rows: list[PersonRow], login: str) -> tuple[PersonRow | None, MemberChange | None]:
    """Removes every row of login from rows -> the entry that decided (deciding_rows) and its `member_removed` {login,
    previous_role} change, or (None, None) if login is not in rows. Edits rows in place and takes no lock. Raises
    LastOwner when login is the only owner."""
    hit = deciding_rows(rows).get(login)
    if hit is None:
        return None, None
    _guard_last_owner(rows, login)
    rows[:] = [x for x in rows if row_login(x) != login]
    return hit, MemberChange("member_removed", {"login": login, "previous_role": role_value(hit.get("role"))})


@dataclass(frozen=True)
class SecondFile:
    """A file that is to follow people.json in one change, the access flag: `staged` writes it beside its place and
    hands over the step that puts it there, `change` is its audit line, and `refused` picks from the logins of
    people.json those whom the instance turns away as things stand, although they have a row."""

    staged: Callable[[], AbstractContextManager[Callable[[], None]]]
    change: MemberChange
    refused: Callable[[Collection[str]], Collection[str]]


def _write_both(
    people: Path,
    before: list[PersonRow],
    after: list[PersonRow],
    second: SecondFile,
    audit: PeopleAudit,
    changes: Sequence[MemberChange],
) -> None:
    """Replace people.json, whose rows are before, with after, and put second in place, so that no moment between the
    writes gives anybody more than they had or were just given.

    The two files cannot be replaced at once, and a process may end, or a disk fail, between any two writes. A row that
    goes is therefore the last to go: while the flag is still off, someone without a row is a stranger, whom an open
    instance lets in as an editor, although the row said viewer. A row whose person the instance turns away now
    (`second.refused`: --allow does not name them) goes with the first write instead: with the flag on, a row lets in.
    The second file is written beside its place before people.json changes, so a full disk changes nothing. OSError from
    that, or from the first write, means that nothing changed; one of `second`'s step that the first write stands; one
    of the last write that only the rows that were to go last still stand. What stands has its audit lines."""
    left = {row_login(row) for row in after}
    out = second.refused({row_login(row) for row in before})
    last = [row for row in before if row_login(row) not in left and row_login(row) not in out]
    waiting = {row_login(row) for row in last}
    standing = [change for change in changes if change.details.get("login") not in waiting]
    with second.staged() as put:
        atomic_write(people, people_text([*after, *last]), mode=0o600)
        try:
            put()
            standing.append(second.change)
            if last:
                atomic_write(people, people_text(after), mode=0o600)
            standing = [*changes, second.change]
        finally:
            for change in standing:
                audit(change.action, change.details)


def people_transaction(
    state: Path,
    step: Callable[[list[PersonRow]], tuple[T, Sequence[MemberChange]]],
    audit: PeopleAudit,
    second: SecondFile | None = None,
) -> T:
    """The one write of people.json for a membership change: takes the people lock once, reads the file, runs
    step(rows), writes the result in people_text's format (atomic, mode 0600) and records each change step returned to
    audit, all while the lock is still held, so audit lines follow the order of the changes. Returns step's result.

    With `second`, a file that must follow people.json (the access flag) changes with it under the same lock, in the
    order _write_both gives, and its audit line comes last. If its step raises, the added and changed rows stand and are
    audited, and the error propagates: the flag is as it was, which is half done rather than nothing. Who that admits
    depends on the run: under --members-only, and on an instance the flag already governed, people.json decides entry
    now, so a row this write created admits that person at once. The caller is the one that can say which of the writes
    stands (its failure value, not a bare error), and the owner can press again since the operation writes a target
    state.

    step edits rows in place and returns (result, changes); it runs under the lock and must not take it again
    (store_lock does not nest). ValueError for an unusable people.json, and anything step raises (ValueError,
    LastOwner), propagates before anything is written or audited. So does LastOwner when the file held an owner and
    step left none: the per-edit guards (remove_member, set_member_role) do not see a step that rewrites rows
    wholesale."""
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    with store_lock(state, "people"):
        rows = load_people(state / PEOPLE_FILE)
        if type(rows) is PeopleUnreadable:
            raise PeopleUnusable(rows.reason)
        before = [row.copy() for row in rows]
        owners = _owners(rows)
        out, changes = step(rows)
        if owners and not _owners(rows):
            raise LastOwner(owners[0])
        if second is not None:
            _write_both(state / PEOPLE_FILE, before, rows, second, audit, changes)
        else:
            atomic_write(state / PEOPLE_FILE, people_text(rows), mode=0o600)
            for change in changes:
                audit(change.action, change.details)
    _forget_readers(state, changes)
    return out


def _forget_readers(state: Path, changes: Sequence[MemberChange]) -> None:
    """Take who was removed out of what a home's readers.json chose them for. The removal stands whatever comes of it: a
    running home looks again (limn.home.agents_service)."""
    gone = [
        login for change in changes if change.action == "member_removed" and is_text(login := change.details["login"])
    ]
    with suppress(OSError):
        forget_people(state, gone)


def known_people(
    people: Iterable[PersonRow],
    actors: Iterable[Mapping[str, object]],
    is_agent: Callable[[Mapping[str, object]], bool],
) -> dict[str, Candidate]:
    """@-tag candidates {login: {login,name,pic?,last_seen?}} - from people.json rows plus flat actor facts.
    The caller's owner extracts actors; this function never interprets their records. An actor is skipped when it has
    no non-empty string login or when is_agent says it is an agent. The first entry seen for a login sets its name; a
    later one only fills a missing pic, and a people.json last_seen is kept. A name comes with its letters composed
    (NFC), whatever form it is stored in, so that what is typed after an '@' matches it. Pure: the caller reads the
    rows."""
    out: dict[str, Candidate] = {}

    def add(login: str, name: object, pic: object, seen: str | None) -> None:
        """Adds a person to out as described above (seen: their people.json last_seen, if any)."""
        shown = unicodedata.normalize("NFC", name if is_shown(name) else login)
        cur = out.setdefault(login, {"login": login, "name": shown})
        if is_shown(pic) and not cur.get("pic"):
            cur["pic"] = pic
        if seen:
            cur["last_seen"] = seen

    for row in people:
        if not is_agent({"login": row["login"]}):
            add(row["login"], row.get("name"), row.get("pic"), row.get("last_seen"))
    for actor in actors:
        login = actor.get("login")
        if is_shown(login) and not is_agent(actor):
            add(login, actor.get("name"), actor.get("pic"), None)
    return out


def candidates(known: Mapping[str, Candidate], role_of: Callable[[str], str]) -> list[Candidate]:
    """GET /api/people's list: the known people (known_people) ordered with everyone who has opened the viewer (a
    last_seen) first, then by name ignoring case, each a copy carrying its role (role_of: the login's role, which the
    caller reads from people.json - limn.security.access.person_role). Pure."""
    ordered = sorted(known.values(), key=lambda x: (x.get("last_seen") is None, x["name"].lower()))
    return [dict(x, role=role_of(x["login"])) for x in ordered]
