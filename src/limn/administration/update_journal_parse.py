"""Validate the small recovery journal before it can identify any unit or package."""

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import TypeGuard

_loads: Callable[[str], object] = json.loads


def _object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def program_name(command: object) -> str:
    """The program of a command that failed, without its folder and its arguments."""
    return str(command[0]).rpartition("/")[2] if _list(command) and command else "a command"


def version_key(version: str) -> tuple[int, ...]:
    """Compare only canonical three-component release versions."""
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", version):
        raise ValueError("expected a stable Limn release version")
    return tuple(map(int, version.split(".")))


@dataclass(frozen=True)
class Pending:
    """Recovery inputs are relative to one account, never executable paths or shell text.

    phase is how far the replacement got: installing; recovering, when the candidate failed and is taken back;
    deferring, when it is taken back because a server was in use; failed, when it could not be taken back. names are the
    servers that have to run previous in the end: those that ran when the replacement began, and for deferring also those
    that somebody has started since. begun are the ones that deferring has begun to bring back, each written down before
    it is restarted."""

    previous: str
    candidate: str
    digest: str
    names: list[str]
    template: bool
    phase: str = "installing"
    begun: tuple[str, ...] = ()


def journal_entry(entry: Pending) -> str:
    """The text of the journal. begun is left out while it is empty, so that an earlier release can read the entry."""
    fields: dict[str, object] = asdict(entry)
    if not entry.begun:
        del fields["begun"]
    return json.dumps(fields)


def _unit_names(values: list[object]) -> list[str]:
    """The names of instances. ValueError for anything else among them and for a name that comes twice."""
    units: list[str] = []
    for name in values:
        if not isinstance(name, str) or not re.fullmatch("[a-z0-9][a-z0-9-]{0,241}", name) or name == "serve":
            raise ValueError("invalid recovery unit")
        units.append(name)
    if len(units) != len(set(units)):
        raise ValueError("duplicate recovery unit")
    return units


def read_pending(raw: str) -> Pending:
    """Reject malformed, incompatible and unsafe journal entries before rollback."""
    data = _loads(raw)
    if not _object(data) or set(data) - {"begun"} != {"previous", "candidate", "digest", "names", "template", "phase"}:
        raise ValueError("invalid auto-update recovery journal")
    previous, candidate, digest = data["previous"], data["candidate"], data["digest"]
    names, template, phase, begun = data["names"], data["template"], data["phase"], data.get("begun", [])
    if not (
        isinstance(previous, str)
        and isinstance(candidate, str)
        and isinstance(digest, str)
        and isinstance(template, bool)
        and isinstance(phase, str)
        and _list(names)
        and _list(begun)
        and version_key(previous) < version_key(candidate)
        and re.fullmatch("[a-f0-9]{64}", digest)
        and phase in ("installing", "recovering", "deferring", "failed")
    ):
        raise ValueError("invalid auto-update recovery journal")
    return Pending(previous, candidate, digest, _unit_names(names), template, phase, tuple(_unit_names(begun)))


def settled_result(raw: str, version: str, status: str, now: int) -> str | None:
    """The record of an installation of version that a person approved in Settings and that ended before it could say how,
    with this status. None when the record is of anything else, and when there is none that can be read."""
    try:
        data = _loads(raw)
    except ValueError:
        return None
    if not _object(data) or data.get("status") != "preparing" or data.get("version") != version:
        return None
    return json.dumps({**data, "status": status, "at": now})
