"""The repository's claims file `.limn/claims.json` (format `limn-claims/1`, docs/adr/0058-document-claims.md) into
DocumentClaims, or the reason it cannot be used.

The file is written by whoever can commit to the repository, so it is untrusted input: parse_claims recognizes it
completely or names why it cannot be used, and nothing here repairs a malformed file. It is as strict as the verdict
words file (limn-verdicts/1): at most CLAIMS_MAX_BYTES, UTF-8 without a byte order mark, no repeated name in an
object, no NaN or Infinity; names the format does not know are ignored. A claim's URL must be an origin a person can
read back - http or https, a valid host, no user information, query or fragment - so a placeholder such as
`https://<device>.<tailnet>.ts.net:18011/` never parses. Pure: bytes in, a value out.
"""

from __future__ import annotations

import ipaddress
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from limn.administration.document_claims_rules import (
    DocumentClaims,
    DocumentPath,
    HomePaper,
    Host,
    InstanceClaim,
    Origin,
    Port,
    Scheme,
)
from limn.platform.json_parse import is_list, is_object

CLAIMS_FORMAT = "limn-claims/1"
CLAIMS_MAX_BYTES = 64 * 1024
LABEL_MAX = 80
DEFAULT_PORTS: dict[Scheme, int] = {"http": 80, "https": 443}
# One DNS label: letters, digits and '-', not starting or ending with '-'; 63 characters at most.
DNS_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
# The address of one paper of a home (limn.runtime.home_launch.BASE).
PAPER_PATH = re.compile(r"/p/([a-z0-9-]{1,40})/?")
# json.loads as a function of object: what it returns is checked here before anything reads it.
_loads: Callable[..., object] = json.loads
# getattr with a default, as a function of object: a parsed command line's values are checked before use.
_attribute: Callable[[object, str, None], object] = getattr
# Characters a label or a document path may not hold: control, format (bidirectional overrides included), surrogate,
# line and paragraph separators.
REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


@dataclass(frozen=True)
class ClaimsMalformed:
    """The claims file breaks a rule of the format; `reason` says which, for a person to fix it."""

    reason: str


class _Invalid(Exception):
    """A rule of the format is broken; caught inside parse_claims and answered as ClaimsMalformed."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """json.loads' object hook: the object, or _Invalid when a name repeats - json would keep the last value silently,
    so a file could show one claim to a reviewer and mean another."""
    out: dict[str, object] = {}
    for name, value in pairs:
        if name in out:
            raise _Invalid("the name %r repeats in an object" % name)
        out[name] = value
    return out


def _no_constant(name: str) -> object:
    """json.loads' constant hook: NaN, Infinity and -Infinity are not JSON."""
    raise _Invalid("%s is not JSON" % name)


def _printable(text: str) -> bool:
    """Whether text holds no character of REFUSED_CATEGORIES."""
    return not any(unicodedata.category(ch) in REFUSED_CATEGORIES for ch in text)


def parse_host(text: str) -> Host | None:
    """The host of a URL as compared (lower case, one trailing dot dropped), or None when it is neither a DNS name of
    DNS_LABEL labels (253 characters at most) nor an IP address."""
    name = text.lower()
    name = name[:-1] if name.endswith(".") else name
    try:
        return Host(str(ipaddress.ip_address(name)))
    except ValueError:
        pass
    if not name or len(name) > 253 or not all(DNS_LABEL.fullmatch(part) for part in name.split(".")):
        return None
    return Host(name)


def parse_origin(text: object) -> Origin | ClaimsMalformed:
    """The origin a claim URL names - scheme, lower-case host, port (the scheme's default when absent) - or why it is
    not one. A paper's path at a home (/p/<id>/) is part of it, any other path and a trailing slash are ignored; user information, a query or a fragment are refused, and so is
    a host that is not a DNS name or an IP address."""
    if not isinstance(text, str) or not text.strip():
        return ClaimsMalformed("a url is a non-empty string")
    if not _printable(text) or any(ch.isspace() for ch in text.strip()):
        return ClaimsMalformed("the url %r holds a space or a control character" % text)
    try:
        parts = urlsplit(text.strip())
        port = parts.port
    except ValueError:
        return ClaimsMalformed("the url %r has an invalid port or host" % text)
    scheme: Scheme
    if parts.scheme.lower() == "https":
        scheme = "https"
    elif parts.scheme.lower() == "http":
        scheme = "http"
    else:
        return ClaimsMalformed("the url %r is not http or https" % text)
    if "@" in parts.netloc:
        return ClaimsMalformed("the url %r holds user information" % text)
    if parts.query or parts.fragment or text.strip().endswith(("?", "#")):
        return ClaimsMalformed("the url %r holds a query or a fragment" % text)
    host = parse_host(parts.hostname or "")
    if host is None:
        return ClaimsMalformed("the url %r has no valid host" % text)
    if port == 0:
        return ClaimsMalformed("the url %r has port 0" % text)
    paper = PAPER_PATH.fullmatch(parts.path)
    at = HomePaper("" if paper is None else paper[1])
    return Origin(scheme, host, Port(port if port is not None else DEFAULT_PORTS[scheme]), at)


def origin_text(origin: Origin) -> str:
    """The origin as a URL a person can paste: scheme://host[:port]/ - the port left out when it is the scheme's
    default, an IPv6 host in brackets, and a home's paper as its path."""
    host = "[%s]" % origin.host if ":" in origin.host else origin.host
    port = "" if origin.port == DEFAULT_PORTS[origin.scheme] else ":%d" % origin.port
    paper = "p/%s/" % origin.paper if origin.paper else ""
    return "%s://%s%s/%s" % (origin.scheme, host, port, paper)


def document_path(text: object) -> DocumentPath | ClaimsMalformed:
    """A claimed document's path below the repository root, or why it is not one: a non-empty string of parts joined
    by '/', none of them empty, '.' or '..', with no leading '/', no backslash and no control character."""
    if not isinstance(text, str) or not text:
        return ClaimsMalformed("a document is a non-empty string")
    if not _printable(text) or "\\" in text:
        return ClaimsMalformed("the document %r holds a backslash or a control character" % text)
    if text.startswith("/"):
        return ClaimsMalformed("the document %r is absolute - name it relative to the repository root" % text)
    if any(part in ("", ".", "..") for part in text.split("/")):
        return ClaimsMalformed("the document %r has an empty, '.' or '..' part" % text)
    return DocumentPath(text)


def _label(entry: dict[str, object]) -> str | None:
    """An entry's optional label: absent or null, or a string of 1 to LABEL_MAX printable characters."""
    label = entry.get("label")
    if label is None:
        return None
    if not isinstance(label, str) or not 1 <= len(label) <= LABEL_MAX or not _printable(label):
        raise _Invalid("a label is a string of 1-%d printable characters" % LABEL_MAX)
    return label


def _instance(entry: object) -> InstanceClaim:
    """One entry of `instances`: an object with a url (parse_origin), an optional label and a list of documents
    (document_path). Other names in it are ignored."""
    if not is_object(entry):
        raise _Invalid("an entry of instances is an object")
    origin = parse_origin(entry.get("url"))
    if isinstance(origin, ClaimsMalformed):
        raise _Invalid(origin.reason)
    items = entry.get("documents")
    if not is_list(items):
        raise _Invalid("the documents of %s are a list" % origin_text(origin))
    paths: list[DocumentPath] = []
    for item in items:
        path = document_path(item)
        if isinstance(path, ClaimsMalformed):
            raise _Invalid(path.reason)
        paths.append(path)
    return InstanceClaim(origin, _label(entry), frozenset(paths))


def parse_claims(raw: bytes) -> DocumentClaims | ClaimsMalformed:
    """The claims raw holds, or why it cannot be used - checked in this order: more than CLAIMS_MAX_BYTES bytes, then
    anything that is not UTF-8 JSON (a byte order mark included) without a repeated name or NaN; a top-level object
    whose format is exactly CLAIMS_FORMAT; instances a list of entries (_instance); no origin in two entries and no
    document in two. Pure and total: any bytes give one of the two answers, never an exception."""
    if len(raw) > CLAIMS_MAX_BYTES:
        return ClaimsMalformed("it is larger than %d bytes" % CLAIMS_MAX_BYTES)
    try:
        text = raw.decode("utf-8")
        if text.startswith("\ufeff"):
            raise _Invalid("it starts with a byte order mark")
        top = _loads(text, object_pairs_hook=_unique_object, parse_constant=_no_constant)
        if not is_object(top) or top.get("format") != CLAIMS_FORMAT:
            raise _Invalid('it is not an object with "format": "%s"' % CLAIMS_FORMAT)
        entries = top.get("instances")
        if not is_list(entries):
            raise _Invalid('"instances" is not a list')
        instances = tuple(_instance(entry) for entry in entries)
    except _Invalid as why:
        return ClaimsMalformed(str(why))
    except UnicodeDecodeError:
        return ClaimsMalformed("it is not UTF-8")
    except (ValueError, RecursionError) as why:
        return ClaimsMalformed("it is not JSON (%s)" % why)
    seen: dict[DocumentPath, Origin] = {}
    for i, claim in enumerate(instances):
        if any(other.origin == claim.origin for other in instances[:i]):
            return ClaimsMalformed("%s has two entries" % origin_text(claim.origin))
        for path in sorted(claim.documents):
            if path in seen:
                return ClaimsMalformed(
                    "%s is claimed by %s and %s" % (path, origin_text(seen[path]), origin_text(claim.origin))
                )
            seen[path] = claim.origin
    return DocumentClaims(instances)


@dataclass(frozen=True)
class ClaimsFlags:
    """A server command line's claims options: --instance-url (None when absent or empty) and --ignore-claims."""

    instance_url: str | None
    ignore: bool


def claims_flags(options: object) -> ClaimsFlags:
    """The claims options of a parsed `limn serve` command line: its instance_url when it is a non-empty string, and
    whether ignore_claims is True. A command line without them (made by hand) has neither."""
    url = _attribute(options, "instance_url", None)
    return ClaimsFlags(
        url if isinstance(url, str) and url else None, _attribute(options, "ignore_claims", None) is True
    )


@dataclass(frozen=True)
class DocumentFlags:
    """A server command line's document options: --manuscript (empty when absent), the --doc values, --main (None
    when absent or empty) and the --doc-build values, whose figure documents may have no map yet
    (docs/adr/0059-figure-document-builds.md D8)."""

    manuscript: str
    docs: tuple[str, ...]
    main: str | None
    builds: tuple[str, ...] = ()


def document_flags(options: object) -> DocumentFlags:
    """The document options of a parsed `limn serve` command line, each kept only when it has its parsed type."""
    manuscript = _attribute(options, "manuscript", None)
    docs = _attribute(options, "doc", None)
    main = _attribute(options, "main", None)
    builds = _attribute(options, "doc_build", None)
    return DocumentFlags(
        manuscript if isinstance(manuscript, str) else "",
        tuple(d for d in docs if isinstance(d, str)) if is_list(docs) else (),
        main if isinstance(main, str) and main else None,
        tuple(b for b in builds if isinstance(b, str)) if is_list(builds) else (),
    )
