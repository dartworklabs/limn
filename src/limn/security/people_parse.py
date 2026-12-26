"""A people.json document (docs/handbook/api.md §사람 목록) as the rows the store writes and the role lookup judges.

A row says what one person may do, so a row that names a person counts whatever else it holds: leaving a listed viewer
out because their name is no text would make them someone nobody has listed, who is an editor on an open instance. A
field of the row that this version reads and cannot use is what is left out. The person a pin names as its author or
closer (is_actor) is judged here too.
"""

from typing import TypedDict, TypeGuard

from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text


class _Named(TypedDict):
    """What every row has (a base class, since Python 3.10 has no typing.Required)."""

    login: str


class PersonRow(_Named, total=False):
    """One row of people.json. role is as stored (limn.security.values.role_value reads it). A row may hold fields of a
    newer version, which stay in it and are written back."""

    name: str | None
    pic: str | None
    role: object
    first_seen: str | None
    last_seen: str | None


_TEXTS = ("name", "pic", "first_seen", "last_seen")


def is_shown(v: object) -> TypeGuard[str]:
    """Is v a text with something in it, as a login, a name or a picture's address must be to be shown?"""
    return is_text(v) and v != ""


def _is_row(v: dict[str, object]) -> TypeGuard[PersonRow]:
    """Does v name a person, with each text field a text, null or absent?"""
    return is_shown(v.get("login")) and all(v.get(key) is None or is_text(v[key]) for key in _TEXTS)


def is_actor(v: object) -> bool:
    """author/*_by must be a {login,name,pic?} string dict - the UI calls name.trim()."""
    return is_object(v) and all(v.get(k) is None or isinstance(v[k], str) for k in ("login", "name", "pic"))


def person_row(entry: object) -> PersonRow | None:
    """entry as a row, without the text fields that are none; None when it names nobody."""
    if not is_object(entry):
        return None
    kept = {key: v for key, v in entry.items() if key not in _TEXTS or v is None or is_text(v)}
    return kept if _is_row(kept) else None


def people_rows(document: object) -> list[PersonRow] | None:
    """The rows of a parsed people.json that name a person, in their order; None when it is no people file
    ({"people": [...]})."""
    listed = document.get("people") if is_object(document) else None
    if not is_list(listed):
        return None
    return [row for row in map(person_row, listed) if row is not None]
