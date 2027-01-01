"""Request-boundary security assembled from explicit run facts."""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from email.message import Message

from limn.runtime.config import RunConfig
from limn.runtime.documents import Doc, document_authority_target
from limn.runtime.resources import RuntimeResources
from limn.security import access, people_store as people
from limn.security.access import AuthorityScope
from limn.security.access_store import AccessFile, read_access
from limn.security.audit import AuditAction, append_audit, audit_entry
from limn.security.people_parse import PersonRow
from limn.security.token_parse import TokenRow
from limn.security.values import ManagedAccess
from limn.web.errors import HTTPError


@dataclass(frozen=True)
class RequestGuards:
    """Identity, admission and route authorization at the HTTP boundary."""

    settings: Callable[[], RunConfig]
    lookups: Callable[[], access.AccessLookups]
    roles: Callable[[], access.PeopleRoles]
    managed: Callable[[], ManagedAccess]
    documents: Callable[[], Sequence[Doc]]
    authority_scope: Callable[[str], AuthorityScope]
    trash_days: int

    @property
    def config(self) -> RunConfig:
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
        """Apply membership and provider admission rules."""
        access.admit(principal, host, headers, self.config.access_settings, self.roles, self.managed)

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

    settings: Callable[[], RunConfig]
    resources: Callable[
        [], RuntimeResources[object, object, object, object, object, object, object, object, object, object]
    ]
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
            listed = self.settings().home is not None and read.managed == "not-managed"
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

    def access_lookups(self) -> access.AccessLookups:
        """Provide identity with current token and role reads and this run's warning memo."""
        return access.AccessLookups(self.current_tokens, self.people_roles, self.resources().loopback_warning)

    def http_audit(self, action: AuditAction, by: Mapping[str, object], details: Mapping[str, object]) -> bool:
        """Append one audit entry outside the pin transaction lock: what was done to pins beside the pins, a change of who
        may do what beside the people."""
        settings = self.settings()
        folder = settings.state if action in ("cleared", "purged") else settings.access_dir
        return append_audit(folder, audit_entry(action, by, "http", details, time.time()))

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
            docs,
            authority_scope,
            trash_days,
        )
