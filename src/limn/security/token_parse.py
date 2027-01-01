"""A tokens.json document (docs/handbook/api.md §토큰) as the entries a bearer token is compared with."""

from typing import TypedDict, TypeGuard

from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text


class _Issued(TypedDict):
    """What every entry has (a base class, since Python 3.10 has no typing.Required)."""

    id: str
    name: str
    hash: str


class TokenRow(_Issued, total=False):
    """One entry of tokens.json: the token's id and name, its hash at rest, and when it was made. owner is the login of
    the person who made it for an agent of theirs on the machine device; paper is the one paper of a home it is good
    for. An entry may hold fields of a newer version, which stay in it and are written back."""

    created: str
    owner: str
    device: str
    paper: str


# What limits a token: an entry whose limit cannot be read accepts nothing, or it would be good for more than it says.
LIMITS = ("owner", "device", "paper")


def _is_row(v: dict[str, object]) -> TypeGuard[TokenRow]:
    """Does v hold a non-empty id, name and hash, a creation time that is a text or absent, and no limit (LIMITS) that is
    anything but a text?"""
    return (
        all(is_text(v.get(key)) and v[key] for key in ("id", "name", "hash"))
        and is_text(v.get("created", ""))
        and all(is_text(v[key]) for key in LIMITS if key in v)
    )


def token_row(entry: object) -> TokenRow | None:
    """entry as a token, without a creation time that is no text; None when it could accept no token."""
    if not is_object(entry):
        return None
    kept = {key: v for key, v in entry.items() if key != "created" or is_text(v)}
    return kept if _is_row(kept) else None


def token_rows(document: object) -> list[TokenRow] | None:
    """The usable entries of a parsed tokens.json, in their order; None when it is no token file ({"tokens": [...]})."""
    listed = document.get("tokens") if is_object(document) else None
    if not is_list(listed):
        return None
    return [row for row in map(token_row, listed) if row is not None]
