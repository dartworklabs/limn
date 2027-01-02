"""links.json (limn-links/1): the other Limns that stand on a home's list (docs/handbook/home.md, §바로가기), and back.

They are no papers and have a file of their own: a version that knows none of them starts without them."""

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from limn.home.rules import ID_RE
from limn.home.values import Link, LinkId, Links, Login, Moment, PaperId, Title, Unknown, Url
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text

SCHEMA = "limn-links/1"
ADDRESS_MAX = 400
_FIELDS = frozenset(["id", "title", "address", "added_by", "added_at"])


@dataclass(frozen=True)
class LinksMalformed:
    """Why a text is no list of links this version can use."""

    why: str


def address_in(value: object) -> Url | None:
    """A web address people can be sent to: http or https, a host, and nobody's name or password in it. None for anything
    else, which a browser might run or read another way than it looks."""
    if not is_text(value) or len(value) > ADDRESS_MAX or not value.isascii() or not value.isprintable():
        return None
    if any(one in value for one in ' \\"<>`'):
        return None
    try:
        parts = urlsplit(value)
        host, _port = parts.hostname, parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc:
        return None
    return Url(value)


def _link(held: object) -> Link | None:
    """One entry, None when it is none."""
    if not is_object(held):
        return None
    wanted, title, by, at = (held.get(name) for name in ("id", "title", "added_by", "added_at"))
    address = address_in(held.get("address"))
    if address is None or not is_text(wanted) or ID_RE.fullmatch(wanted) is None:
        return None
    if not is_text(title) or not is_text(by) or not is_text(at):
        return None
    unknown = Unknown({key: value for key, value in held.items() if key not in _FIELDS})
    return Link(LinkId(PaperId(wanted)), Title(title), address, Login(by), Moment(at), unknown)


def links_in(document: object) -> Links | LinksMalformed:
    """The links of a parsed links.json. One entry that cannot be used refuses the file: the next change would write it
    away."""
    if not is_object(document) or document.get("schema") != SCHEMA:
        return LinksMalformed("it is not a %s file" % SCHEMA)
    listed = document.get("links")
    if not is_list(listed):
        return LinksMalformed("it has no list of links")
    links = [link for held in listed if (link := _link(held)) is not None]
    if len(links) != len(listed):
        return LinksMalformed("an entry is no link")
    if len({link.id for link in links}) != len(links):
        return LinksMalformed("two links have one id")
    return Links(tuple(links), Unknown({k: v for k, v in document.items() if k not in ("schema", "links")}))


def _fields(link: Link) -> Mapping[str, object]:
    """A link as it is stored."""
    return {
        "id": link.id,
        "title": link.title,
        "address": link.address,
        "added_by": link.added_by,
        "added_at": link.added_at,
        **link.unknown,
    }


def links_document(links: Links) -> dict[str, object]:
    """links.json's document."""
    return {"schema": SCHEMA, "links": [_fields(link) for link in links.listed], **links.unknown}
