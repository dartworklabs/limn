"""Request-boundary security assembled from explicit run facts."""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from email.message import Message
from pathlib import Path
from typing import Protocol

from limn.runtime.config import AccessOptions, UiLang
from limn.runtime.documents import Doc, document_authority_target
from limn.security import access, people_store as people
from limn.security.access import AccessSettings, AuthorityScope
from limn.security.access_store import AccessFile, read_access
from limn.security.audit import AuditAction, append_audit, audit_entry
from limn.security.people_parse import PersonRow
from limn.security.readers_parse import ReaderBook, ReadersUnusable
from limn.security.readers_service import Sight
from limn.security.readers_store import read_readers
from limn.security.token_parse import TokenRow
from limn.security.values import NO_SUCH_PAPER, ManagedAccess
from limn.web.errors import HTTPError


class AccessRun(Protocol):
    """What a listener's run says of who may come in: a paper server's settings, or a home's."""

    @property
    def access(self) -> AccessOptions:
        """How people are known."""
        ...

    @property
    def access_settings(self) -> AccessSettings:
        """The same as identify() and admit() read it."""
        ...

    @property
    def origin_check(self) -> bool:
        """Whether Host and Origin are checked."""
        ...

    @property
    def ui_lang(self) -> UiLang | None:
        """The language of a page for a browser that names none."""
        ...

    @property
    def state(self) -> Path:
        """Where what was done to pins is recorded."""
        ...

    @property
    def access_dir(self) -> Path:
        """Where the three files below are, and the record of their changes."""
        ...

    @property
    def people_file(self) -> Path:
        """people.json."""
        ...

    @property
    def access_file(self) -> Path:
        """access.json."""
        ...

    @property
    def tokens_file(self) -> Path:
        """tokens.json."""
        ...

    @property
    def readers_file(self) -> Path:
        """readers.json."""
        ...

    @property
    def listed_only(self) -> bool:
        """Whether nobody comes in who is not in people.json, whatever access.json leaves open."""
        ...


class AccessResources(Protocol):
    """What a process keeps of the access files, and the warnings it gives once."""

    @property
    def tokens_cache(self) -> access.FileCache[list[TokenRow] | access.TokensUnreadable]:
        """tokens.json as read last."""
        ...

    @property
    def roles_cache(self) -> access.FileCache[access.PeopleRoles]:
        """The roles of people.json as read last."""
        ...

    @property
    def access_cache(self) -> access.FileCache[AccessFile]:
        """access.json as read last."""
        ...

    @property
    def readers_cache(self) -> access.FileCache[ReaderBook | ReadersUnusable]:
        """readers.json as read last."""
        ...

    @property
    def readers_warning(self) -> access.BreakageWarning:
        """For a readers.json that cannot be used."""
        ...

    @property
    def tokens_warning(self) -> access.BreakageWarning:
        """For a tokens.json that cannot be used."""
        ...

    @property
    def access_warning(self) -> access.BreakageWarning:
        """For an access.json that cannot be used."""
        ...

    @property
    def loopback_warning(self) -> access.WarnOnce:
        """For an agent without a token."""
        ...


@dataclass(frozen=True)
class DoorGuards:
    """Identity and admission at the HTTP boundary."""

    settings: Callable[[], AccessRun]
    lookups: Callable[[], access.AccessLookups]
    roles: Callable[[], access.PeopleRoles]
    managed: Callable[[], ManagedAccess]
    sight: Callable[[access.Principal], Sight]

    @property
    def config(self) -> AccessRun:
        """Read current run settings at the request boundary."""
        return self.settings()

    def host_ok(self, host: str) -> bool:
        """Return whether ``Host`` is admitted by this run."""
        return access.host_ok(host, self.config.access.public_hosts)

    def origin_ok(self, origin: str, host: str | None) -> bool:
        """Return whether ``Origin`` is on the admitted side of ``Host``."""
        return access.origin_ok(origin, host, self.config.access.public_hosts)

    def fetch_site_ok(self, method: str, value: str | None) -> bool:
        """Return whether a request's ``Sec-Fetch-Site`` lets it change state."""
        return access.fetch_site_ok(method, value)

    def identify(self, headers: Message, peer: str) -> access.Principal:
        """Identify one request from headers, peer and current file-backed facts."""
        return access.identify(headers, peer, self.config.access_settings, self.lookups())

    def admit(self, principal: access.Principal, host: str | None, headers: Message | None = None) -> None:
        """Apply membership and provider admission rules, and for a paper of a home whether this principal may see it. One
        they may not see is answered as one that is not there, so that nobody learns of it."""
        settings = self.config.access_settings
        access.admit(principal, host, headers, settings, self.roles, self.managed)
        if settings.paper is not None and not self.sight(principal).sees(settings.paper):
            raise HTTPError(404, NO_SUCH_PAPER, reason="no_such_paper")


@dataclass(frozen=True)
class RequestGuards(DoorGuards):
    """The same, and the authorization of a paper server's routes."""

    documents: Callable[[], Sequence[Doc]]
    authority_scope: Callable[[str], AuthorityScope]
    trash_days: int

    def admit(self, principal: access.Principal, host: str | None, headers: Message | None = None) -> None:
        """The same, and of a home's paper nothing while a folder of it leads elsewhere: the home's account can read
        every other paper there, and the tokens."""
        super().admit(principal, host, headers)
        if self.config.access_settings.paper is not None and any(doc.strays() for doc in self.documents()):
            raise HTTPError(
                503, "원고 폴더가 다른 곳을 가리키는 링크로 바뀌어 열지 않습니다.", reason="manuscript_strays"
            )

    def check_role(self, principal: access.Principal, path: str) -> None:
        """Apply the role rule for a mutation path."""
        access.check_role(principal, path, self.trash_days)

    def authorize_post(self, principal: access.Principal, path: str, doc: Doc | None = None) -> access.PostAuthority:
        """Bind an admitted mutation to its service resources and optional document."""
        operation, _ = access.post_operation(path)
        if doc is not None and not any(doc is served for served in self.documents()):
            raise HTTPError(403, "요청 권한이 올바르지 않습니다.", reason="invalid_authority")
        return access.issue_post_authority(
            principal,
            path,
            self.authority_scope(operation),
            None if doc is None else document_authority_target(doc),
            self.trash_days,
        )

    def check_read(self, path: str, principal: access.Principal) -> None:
        """Reject a read path absent from the declared access table, or an owner-only one for another role."""
        access.check_read(path, principal)


@dataclass(frozen=True)
class SecurityApplication:
    """Current file-backed identity facts and audit persistence for one run."""

    settings: Callable[[], AccessRun]
    resources: Callable[[], AccessResources]
    load_people: Callable[[], list[PersonRow] | people.PeopleUnreadable]

    def current_tokens(self) -> list[TokenRow]:
        """The tokens accepted now: re-read when the file changes. A file that cannot be used holds none and warns
        once per breakage."""
        resources, path = self.resources(), self.settings().tokens_file

        def load() -> list[TokenRow] | access.TokensUnreadable:
            """Read the file and let the process's warning see the result."""
            read = access.read_tokens(path)
            resources.tokens_warning.note(read.reason if type(read) is access.TokensUnreadable else None)
            return read

        tokens = resources.tokens_cache.get(path, load, lambda read: type(read) is not access.TokensUnreadable)
        return [] if type(tokens) is access.TokensUnreadable else tokens

    def people_roles(self) -> access.PeopleRoles:
        """Refresh role facts fail-closed after people-file edits or repairs."""
        return self.resources().roles_cache.get(
            self.settings().people_file,
            lambda: access.people_roles_of(self.load_people()),
            lambda roles: type(roles) is not people.PeopleUnreadable,
        )

    def access_file(self) -> AccessFile:
        """What access.json says now: re-read when the file changes. A file that cannot be used is "unusable" and
        warns once per breakage."""
        resources, path = self.resources(), self.settings().access_file

        def load() -> AccessFile:
            """Read the file and let the process's warning see the result."""
            read = read_access(path)
            resources.access_warning.note(read.reason)
            # A home's people are always a list: without the file nobody is let in who is not on it.
            listed = self.settings().listed_only and read.managed == "not-managed"
            return replace(read, managed="managed") if listed else read

        return resources.access_cache.get(path, load, lambda read: read.managed != "unusable")

    def managed_access(self) -> ManagedAccess:
        """Whether access.json hands admission to people.json now."""
        return self.access_file().managed

    def row_admits(self, login: str) -> bool:
        """Whether a people.json row is what lets this login in now (access.row_admits)."""
        return access.row_admits(login, self.managed_access(), self.settings().access_settings)

    def member_rows(self) -> list[PersonRow] | None:
        """The rows of people.json now, or None while the file cannot be used."""
        rows = self.load_people()
        return None if type(rows) is people.PeopleUnreadable else rows

    def role_of(self, login: str) -> access.Role:
        """Return the current role of one person, including unreadable-file policy."""
        return access.person_role(self.people_roles(), login)

    def readers(self) -> ReaderBook | ReadersUnusable:
        """Who may see which paper now: re-read when the file changes, with one warning for each breakage."""
        resources, path = self.resources(), self.settings().readers_file

        def load() -> ReaderBook | ReadersUnusable:
            """Read the file and let the process's warning see the result."""
            read = read_readers(path)
            resources.readers_warning.note(read.reason if type(read) is ReadersUnusable else None)
            return read

        return resources.readers_cache.get(path, load, lambda read: type(read) is ReaderBook)

    def sight(self, principal: access.Principal) -> Sight:
        """What this principal may see of the papers. An agent sees what the person it stands for may see now."""
        if principal.via == "token":
            maker = principal.maker
            owns = maker is not None and self.role_of(maker) == "owner"
            return Sight(self.readers(), owns, maker, principal.only)
        login = None if principal.via == "loopback-agent" else principal.actor["login"]
        return Sight(self.readers(), principal.role == "owner", login)

    def shows_this_run_to(self, login: str) -> bool:
        """Whether a person may see what this run shows: a home's paper that not everybody sees, or anything else."""
        paper = self.settings().access_settings.paper
        return paper is None or Sight(self.readers(), self.role_of(login) == "owner", login).sees(paper)

    def access_lookups(self) -> access.AccessLookups:
        """Provide identity with current token and role reads and this run's warning memo."""
        return access.AccessLookups(self.current_tokens, self.people_roles, self.resources().loopback_warning)

    def http_audit(self, action: AuditAction, by: Mapping[str, object], details: Mapping[str, object]) -> bool:
        """Append one audit entry outside the pin transaction lock: what was done to pins beside the pins, a change of who
        may do what beside the people."""
        settings = self.settings()
        folder = settings.state if action in ("cleared", "purged") else settings.access_dir
        return append_audit(folder, audit_entry(action, by, "http", details, time.time()))

    def door(self, settings: Callable[[], AccessRun]) -> DoorGuards:
        """Who comes in by one of a home's doors: settings says for which paper's requests it is."""
        return DoorGuards(settings, self.access_lookups, self.people_roles, self.managed_access, self.sight)

    def guards(
        self,
        docs: Callable[[], Sequence[Doc]],
        authority_scope: Callable[[str], AuthorityScope],
        trash_days: int,
    ) -> RequestGuards:
        """Assemble guards from current security facts and effect-owner bindings."""
        return RequestGuards(
            self.settings,
            self.access_lookups,
            self.people_roles,
            self.managed_access,
            self.sight,
            docs,
            authority_scope,
            trash_days,
        )
