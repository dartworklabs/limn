"""Validate the small recovery journal before it can identify any unit or package."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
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
    deferring, when it is taken back because a server was in use; failed, when it could not be taken back."""

    previous: str
    candidate: str
    digest: str
    names: list[str]
    template: bool
    phase: str = "installing"


def read_pending(raw: str) -> Pending:
    """Reject malformed, incompatible and unsafe journal entries before rollback."""
    data = _loads(raw)
    if not _object(data) or set(data) != {"previous", "candidate", "digest", "names", "template", "phase"}:
        raise ValueError("invalid auto-update recovery journal")
    previous, candidate, digest = data["previous"], data["candidate"], data["digest"]
    names, template, phase = data["names"], data["template"], data["phase"]
    if not (
        isinstance(previous, str)
        and isinstance(candidate, str)
        and isinstance(digest, str)
        and isinstance(template, bool)
        and isinstance(phase, str)
        and _list(names)
        and version_key(previous) < version_key(candidate)
        and re.fullmatch("[a-f0-9]{64}", digest)
        and phase in ("installing", "recovering", "deferring", "failed")
    ):
        raise ValueError("invalid auto-update recovery journal")
    units: list[str] = []
    for name in names:
        if not isinstance(name, str) or not re.fullmatch("[a-z0-9][a-z0-9-]{0,241}", name) or name == "serve":
            raise ValueError("invalid recovery unit")
        units.append(name)
    if len(units) != len(set(units)):
        raise ValueError("duplicate recovery unit")
    return Pending(previous, candidate, digest, units, template, phase)
