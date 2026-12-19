"""Concrete HTTP application containing only request-boundary collaborators."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, TypeAlias

from limn.runtime.activity import RequestActivity
from limn.runtime.config import RunConfig
from limn.runtime.documents import Doc, DocNotFound
from limn.security import access
from limn.security.application import RequestGuards
from limn.web.errors import Messages
from limn.web.routes import PathPolicy, RouteBundle

Json: TypeAlias = dict[str, Any]
Query: TypeAlias = dict[str, list[str]]
Document: TypeAlias = Doc
Principal: TypeAlias = access.Principal


class PeopleRecorder(Protocol):
    """The human-change recording operation needed after successful changing POSTs."""

    def record(self, actor: Json, now: float | None = None, role: access.Role | None = None) -> bool:
        """Record a real human change with the verified role; return whether the file changed."""
        ...


@dataclass(frozen=True)
class DocumentSelector:
    """Choose the target document using the run's current document list."""

    select: Callable[[str | None, object], Doc | DocNotFound]


@dataclass(frozen=True)
class RouteRegistry:
    """The complete route bundle in stable dispatch order."""

    bundle: RouteBundle


@dataclass(frozen=True)
class WebApplication:
    """A listener's guards, target selection, dispatch, human-change recorder and in-memory request activity."""

    settings: Callable[[], RunConfig]
    guards: RequestGuards
    selector: DocumentSelector
    routes: RouteRegistry
    recorder: PeopleRecorder
    messages: Callable[[], Messages]
    header_text: Callable[[object], str]
    # The fixed policy headers of the paths that registered them (RouteBundle.policies), read only to send a response -
    # apart from routes, which only dispatch reads, so a refusal can be seen to reach no route.
    policies: Mapping[str, PathPolicy]
    activity: RequestActivity
