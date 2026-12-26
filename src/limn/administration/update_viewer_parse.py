"""Strict account records for operator grants and a single accepted proposal."""

import re
from dataclasses import dataclass

from limn.platform.json_parse import is_object
from limn.security.values import valid_login

from .update_artifacts_parse import metadata_object
from .update_journal_parse import version_key


def _unit_name(name: str) -> bool:
    return name != "serve" and bool(re.fullmatch("[a-z0-9][a-z0-9-]{0,241}", name))


@dataclass(frozen=True)
class Grant:
    """One explicitly selected instance, authentication provider and human."""

    name: str
    provider: str
    login: str
    generation: str

    def __post_init__(self) -> None:
        """Check the CLI inputs and the reloaded grant identically."""
        if (
            not _unit_name(self.name)
            or self.provider not in ("local", "tailscale", "trusted-proxy")
            or not valid_login(self.login)
            or not re.fullmatch("[a-f0-9]{32}", self.generation)
        ):
            raise ValueError("invalid viewer update grant")


def parse_grants(raw: str) -> dict[str, Grant]:
    """Validate the entire operator roster, including legacy single-owner records."""
    value = metadata_object(raw.encode())
    if set(value) != {"name", "provider", "owners"}:
        one = _grant(value)
        return {one.login: one}
    owners = value["owners"]
    if not is_object(owners) or not owners:
        raise ValueError("invalid viewer update owners")
    name, provider = _text(value["name"]), _text(value["provider"])
    grants = {login: Grant(name, provider, login, _text(key)) for login, key in owners.items()}
    if len({grant.generation for grant in grants.values()}) != len(grants):
        raise ValueError("shared viewer update generation")
    return grants


def _grant(value: dict[str, object]) -> Grant:
    if set(value) != {"name", "provider", "login", "generation"}:
        raise ValueError("unknown grant")
    return Grant(*(_text(item) for item in (value["name"], value["provider"], value["login"], value["generation"])))


def _text(item: object) -> str:
    if not isinstance(item, str) or not item or not item.isprintable():
        raise ValueError("invalid text")
    return item


def _number(item: object) -> int:
    if type(item) is not int or not 0 <= item < 2**53:
        raise ValueError("invalid counter")
    return item


@dataclass(frozen=True)
class Proposal:
    """A private, short-lived capability. Only its opaque ID and summary go to the browser."""

    grant: Grant
    current: str
    candidate: str
    commit: str
    fleet: dict[str, int]
    people: str
    expires: int
    ticket: str
    cutoff: int = 0


def parse_proposal(raw: str) -> Proposal:
    """Validate a queued job after crossing the service boundary."""
    value = metadata_object(raw.encode())
    if set(value) != set(Proposal.__dataclass_fields__):
        raise ValueError("invalid proposal fields")
    scope, targets = value["grant"], value["fleet"]
    if not is_object(scope) or not is_object(targets):
        raise ValueError("invalid scope")
    grant = _grant(scope)
    fleet = {name: _number(pid) for name, pid in targets.items()}
    if grant.name not in fleet or not all(_unit_name(name) and pid for name, pid in fleet.items()):
        raise ValueError("invalid restart set")
    current, candidate = _text(value["current"]), _text(value["candidate"])
    commit, ticket = _text(value["commit"]), _text(value["ticket"])
    people = _text(value["people"])
    if (
        version_key(current) >= version_key(candidate)
        or not re.fullmatch("[a-f0-9]{40}", commit)
        or not re.fullmatch("[a-f0-9]{32}", ticket)
        or not people.startswith("/")
    ):
        raise ValueError("invalid approval")
    return Proposal(
        grant, current, candidate, commit, fleet, people, _number(value["expires"]), ticket, _number(value["cutoff"])
    )


def parse_result(raw: str, grant: Grant, people: str, now: int) -> dict[str, object]:
    """Only the designated listener's latest job may report a bounded status to its owner."""
    item = metadata_object(raw.encode())
    if item.get("generation") != grant.generation or item.get("people") != people:
        return {}
    status, ticket, version = (_text(item.get(k)) for k in ("status", "ticket", "version"))
    at, retry = _number(item.get("at")), _number(item.get("retry", 0))
    version_key(version)
    if status not in ("queued", "preparing", "updated", "busy", "rolled_back", "failed") or not re.fullmatch(
        "[a-f0-9]{32}", ticket
    ):
        raise ValueError("invalid viewer update result")
    if status == "queued" and now > at + 180:
        status = "failed"
    result: dict[str, object] = dict(status=status, ticket=ticket, version=version, at=at)
    if retry:
        result["retry"] = min(retry, max(0, at + retry - now))  # the clock may have been set back since
    return result
