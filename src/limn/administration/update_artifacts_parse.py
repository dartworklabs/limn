"""Recognize stable GitHub releases, official Git refs and uv installation receipts."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TypeGuard

from .update_journal_parse import version_key

REPOSITORY = "https://github.com/dartworklabs/limn"
_SSH = "ssh://git@github.com/dartworklabs/limn"
_OFFICIAL = {REPOSITORY, REPOSITORY + ".git", _SSH, _SSH + ".git"}
MAX_RELEASE_BYTES = 1024 * 1024
_loads: Callable[..., object] = json.loads


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject ambiguous metadata instead of silently keeping the last occurrence."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate metadata key")
    return result


def _invalid_constant(_text: str) -> object:
    """NaN and infinity are not JSON numbers."""
    raise ValueError("invalid JSON number")


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    """Whether a decoded JSON value is an object. Its own copy of limn.platform.json_parse's: the runner that rolls
    an update back holds this file and runs where Limn is not installed."""
    return isinstance(value, dict)


def metadata_object(raw: bytes) -> dict[str, object]:
    """Require a UTF-8 object and never expose untrusted text in a diagnostic."""
    try:
        value = _loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        raise RuntimeError("invalid update metadata") from None
    if not is_object(value):
        raise RuntimeError("invalid update metadata")
    return value


def matches_version(raw: bytes, expected: str) -> bool:
    """Only an unambiguous Limn version response can certify a running server."""
    try:
        return metadata_object(raw) == {"name": "limn", "version": expected}
    except RuntimeError:
        return False


def stable_key(version: str) -> tuple[int, ...]:
    """Allow only canonical versions in package names, Git refs and numeric comparisons."""
    try:
        return version_key(version)
    except ValueError:
        raise RuntimeError("expected a stable Limn release version") from None


def wheel_name(version: str) -> str:
    """Return the only supported pure-Python distribution filename for this release."""
    stable_key(version)
    return f"dartwork_limn-{version}-py3-none-any.whl"


def release_version(raw: bytes) -> str:
    """Read the public Latest Release tag only if GitHub marks the release as published and stable."""
    if len(raw) > MAX_RELEASE_BYTES:
        raise RuntimeError("GitHub release metadata too large")
    data = metadata_object(raw)
    tag, published = data.get("tag_name"), data.get("published_at")
    if data.get("draft") is not False or data.get("prerelease") is not False:
        raise RuntimeError("GitHub release is not stable")
    if not isinstance(tag, str) or not tag.startswith("v") or not isinstance(published, str):
        raise RuntimeError("invalid GitHub release")
    try:
        datetime.strptime(published, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise RuntimeError("invalid GitHub publication date") from None
    stable_key(tag[1:])
    return tag[1:]


def tag_commit(raw: str, tag: str) -> str:
    """Pin the peeled commit of an annotated tag, or the single lightweight tag's object."""
    refs: dict[str, str] = {}
    for line in raw.splitlines():
        sha, _, ref = line.partition("\t")
        if not re.fullmatch("[a-f0-9]{40}", sha) or ref not in (tag, tag + "^{}") or ref in refs:
            raise RuntimeError("invalid official Git tag")
        refs[ref] = sha
    if tag not in refs:
        raise RuntimeError("missing official Git tag")
    return refs.get(tag + "^{}", refs[tag])


@dataclass(frozen=True)
class GitInstall:
    """The recorded Git commit still needs comparison with the official tag."""

    commit: str


@dataclass(frozen=True)
class WheelInstall:
    """uv may omit the archive hash, so the updater always requires its own receipt too."""

    digest: str | None


def installed_source(raw: bytes, version: str, retained_uri: str) -> GitInstall | WheelInstall:
    """Accept one unambiguous PEP 610 source, bound to this version or the exact retained wheel."""
    data = metadata_object(raw)
    url, git, archive = data.get("url"), data.get("vcs_info"), data.get("archive_info")
    if "dir_info" in data or "subdirectory" in data or not isinstance(url, str):
        raise RuntimeError("unsupported Limn installation source")
    if url in _OFFICIAL and is_object(git) and "archive_info" not in data:
        commit = git.get("commit_id")
        if (
            git.get("vcs") == "git"
            and isinstance(commit, str)
            and re.fullmatch("[a-f0-9]{40}", commit)
            and git.get("requested_revision", commit) in (f"v{version}", commit)
        ):
            return GitInstall(commit)
    if url == retained_uri and is_object(archive) and "vcs_info" not in data:
        if not archive:
            return WheelInstall(None)
        hashes = archive.get("hashes", {})
        if is_object(hashes):
            legacy = archive.get("hash")
            digest = hashes.get("sha256", legacy.removeprefix("sha256=") if isinstance(legacy, str) else None)
            if (
                isinstance(digest, str)
                and re.fullmatch("[a-f0-9]{64}", digest)
                and archive.get("hash", f"sha256={digest}") == f"sha256={digest}"
            ):
                return WheelInstall(digest)
    raise RuntimeError("unsupported Limn installation source")
