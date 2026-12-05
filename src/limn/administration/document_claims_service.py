"""Document claims at a start (docs/adr/0058-document-claims.md): find the repository's `.limn/claims.json`, read it,
judge the documents a start would serve, and say what that means - for the server (startup_claims) and for the
instance manager, which calls `command` (`limn add`, `limn doc add`, `limn start`, `limn status`, `limn snippet`).

The repository root is the nearest folder at or above the resolved manuscript folder that holds a repository's `.git`
(a folder with a HEAD in a clone, a `gitdir:` file in a worktree or submodule) - git itself is not asked: another account's checkout is exactly
the case claims are for, and there git refuses the repository as of dubious ownership. The claims file is read like
a manuscript file (limn.platform.files.read_file_bounded: no symlink on the way, a regular file, a bounded read). No
repository or no file means no claims, and a start goes on as before. A file that cannot be used refuses the
instance manager's commands (a new instance is not made while the claims cannot be checked) but only warns the
server, which may be the claimed instance itself.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.administration.document_claims_parse import (
    CLAIMS_FORMAT,
    CLAIMS_MAX_BYTES,
    ClaimsMalformed,
    claims_flags,
    origin_text,
    parse_claims,
    parse_host,
    parse_origin,
)
from limn.administration.document_claims_rules import (
    ClaimedElsewhere,
    ClaimedHere,
    ClaimedOnThisMachine,
    DocumentClaims,
    DocumentKey,
    DocumentPath,
    Host,
    InstanceClaim,
    InstanceName,
    Judged,
    Origin,
    OwnAddresses,
    Port,
    ServedDocument,
    Sibling,
    Unclaimed,
    Verdict,
    blocking,
    claimable,
    judge_all,
    served_here,
)
from limn.platform.files import BoundedBytes, FileAbsent, OverLimit, ReadRefused, read_file_bounded
from limn.platform.never import assert_never

CLAIMS_FILE = Path(".limn") / "claims.json"


@dataclass(frozen=True)
class NoRepository:
    """No folder at or above the manuscript holds a `.git` entry: no claims apply."""


@dataclass(frozen=True)
class NoClaimsFile:
    """The repository at `root` has no `.limn/claims.json`: no claims apply."""

    root: Path


@dataclass(frozen=True)
class ClaimsUnusable:
    """The repository at `root` has a claims file that cannot be used, for `reason`."""

    root: Path
    reason: str


@dataclass(frozen=True)
class ClaimsRead:
    """The repository at `root` declares `claims`."""

    root: Path
    claims: DocumentClaims


ClaimsReport = NoRepository | NoClaimsFile | ClaimsUnusable | ClaimsRead


def _holds_repository(folder: Path) -> bool:
    """Whether `folder` holds a `.git` that looks like git's: a folder with a HEAD (a clone), or a regular file that
    starts with `gitdir:` (a worktree or submodule). A stray empty `.git` is passed over, as git passes over it."""
    dot_git = folder / ".git"
    if os.path.isdir(dot_git):
        return os.path.lexists(dot_git / "HEAD")
    found = read_file_bounded(dot_git, 4096)
    match found:
        case BoundedBytes():
            return found.data.startswith(b"gitdir:")
        case FileAbsent() | OverLimit() | ReadRefused():
            return False
        case _:
            assert_never(found)


def repository_root(folder: Path) -> Path | None:
    """The nearest folder at or above the resolved `folder` that holds a repository's `.git` (_holds_repository), or
    None. git itself is not asked (see the module docstring)."""
    for candidate in (folder, *folder.parents):
        if _holds_repository(candidate):
            return candidate
    return None


def read_claims(manuscript: Path) -> ClaimsReport:
    """What the repository holding `manuscript` declares: no repository, no file, a file that cannot be used (it
    cannot be read, is over CLAIMS_MAX_BYTES or breaks the format), or the claims."""
    root = repository_root(manuscript.expanduser().resolve())
    if root is None:
        return NoRepository()
    found = read_file_bounded(root / CLAIMS_FILE, CLAIMS_MAX_BYTES)
    match found:
        case FileAbsent():
            return NoClaimsFile(root)
        case ReadRefused():
            return ClaimsUnusable(root, "it cannot be read (a symlink, not a regular file, or no permission)")
        case OverLimit():
            return ClaimsUnusable(root, "it is larger than %d bytes" % CLAIMS_MAX_BYTES)
        case BoundedBytes():
            parsed = parse_claims(found.data)
            match parsed:
                case ClaimsMalformed():
                    return ClaimsUnusable(root, parsed.reason)
                case DocumentClaims():
                    return ClaimsRead(root, parsed)
                case _:
                    assert_never(parsed)
        case _:
            assert_never(found)


def claims_file(root: Path) -> Path:
    """Where the repository at `root` keeps its claims."""
    return root / CLAIMS_FILE


def served_documents(root: Path, documents: Sequence[tuple[str, Path]]) -> tuple[ServedDocument, ...]:
    """The (key, file) documents of a start as the claims name them: each file resolved, its path below `root` in
    POSIX form - none when it resolves outside the repository."""
    out: list[ServedDocument] = []
    for key, file in documents:
        real = file.expanduser().resolve()
        try:
            path: DocumentPath | None = DocumentPath(real.relative_to(root).as_posix())
        except ValueError:
            path = None
        out.append(ServedDocument(DocumentKey(key), path))
    return tuple(out)


def public_origins(public_hosts: Sequence[tuple[str, int | None]]) -> frozenset[Origin]:
    """The https origins of --public-host entries (name, port or None for 443), as the access checks take them. A
    name that is not a valid host is left out."""
    out: set[Origin] = set()
    for name, port in public_hosts:
        host = parse_host(name)
        if host is not None:
            out.add(Origin("https", host, Port(port or 443)))
    return frozenset(out)


def own_addresses(
    instance_url: str | None, public_hosts: Sequence[tuple[str, int | None]], siblings: Sequence[tuple[str, str]]
) -> OwnAddresses | ClaimsMalformed:
    """This start's addresses: the origin of `instance_url` (its host is this machine's) and of each public host, and
    the configured siblings (name, URL) whose URL parses. A given instance_url that is not an http(s) URL is answered
    with the reason instead."""
    origins = set(public_origins(public_hosts))
    machine: set[Host] = set()
    if instance_url:
        own = parse_origin(instance_url)
        match own:
            case ClaimsMalformed():
                return own
            case Origin():
                origins.add(own)
                machine.add(own.host)
            case _:
                assert_never(own)
    known: list[Sibling] = []
    for name, url in siblings:
        sibling = parse_origin(url)
        match sibling:
            case ClaimsMalformed():
                continue
            case Origin():
                known.append(Sibling(InstanceName(name), sibling))
            case _:
                assert_never(sibling)
    return OwnAddresses(frozenset(origins), frozenset(machine), tuple(known))


def claimant(verdict: Verdict) -> str:
    """Who serves a document, for a person: this instance, nobody, or the claiming URL with its label and, on this
    machine, the instance's name."""
    match verdict:
        case ClaimedHere():
            return "claimed by this instance"
        case Unclaimed():
            return "unclaimed"
        case ClaimedElsewhere():
            return "claimed by %s" % _named(verdict.claim)
        case ClaimedOnThisMachine():
            where = "instance '%s' on this machine" % verdict.sibling if verdict.sibling else "on this machine"
            return "claimed by %s - %s" % (_named(verdict.claim), where)
        case _:
            assert_never(verdict)


def _named(claim: InstanceClaim) -> str:
    """The claim's URL, followed by its label in parentheses when it has one."""
    return origin_text(claim.origin) + (" (%s)" % claim.label if claim.label else "")


def _document(judged: Judged) -> str:
    """A served document as messages name it: its path below the repository, then its key."""
    return "%s (%s)" % (judged.document.path or "(outside the repository)", judged.document.key)


def refusal_message(action: str, read: ClaimsRead, blocked: Sequence[Judged]) -> str:
    """Why `action` (start, add 'name', ...) is refused, and what to do instead: each blocked document with the
    instance that claims it, then the way forward for a document claimed elsewhere and for one claimed by another
    instance on this machine."""
    lines = [
        "limn: refusing to %s: %s claimed by another Limn instance in %s:"
        % (action, "a document is" if len(blocked) == 1 else "%d documents are" % len(blocked), claims_file(read.root))
    ]
    lines.extend("  %s: %s" % (_document(j), claimant(j.verdict)) for j in blocked)
    lines.append("One document is served by one Limn instance.")
    advice: list[str] = []
    for j in blocked:
        match j.verdict:
            case ClaimedElsewhere():
                line = (
                    "Put your pins on the instance that claims it (an agent: use that URL), or add your document to "
                    "that instance with limn doc add on its machine; if you cannot reach it, ask its owner. To move a "
                    "claim, change .limn/claims.json in a pull request."
                )
            case ClaimedOnThisMachine(sibling=None):
                line = (
                    "%s is on this machine: find its instance (limn list), or make this instance the one at that "
                    "address (limn add <name> --ts-port %d ...)."
                    % (origin_text(j.verdict.claim.origin), j.verdict.claim.origin.port)
                )
            case ClaimedOnThisMachine():
                line = "Use instance '%s' instead (limn start %s)." % (j.verdict.sibling, j.verdict.sibling)
            case ClaimedHere() | Unclaimed():
                continue
            case _:
                assert_never(j.verdict)
        if line not in advice:
            advice.append(line)
    lines.extend(advice)
    lines.append("--ignore-claims %s anyway." % ("starts" if action.startswith("start") else "goes on"))
    return "\n".join(lines)


def ignored_warning(read: ClaimsRead, blocked: Sequence[Judged]) -> str:
    """The loud warning of a start that goes on with --ignore-claims although another instance claims documents."""
    lines = [
        "limn: WARNING: --ignore-claims: serving documents another Limn instance claims in %s:" % claims_file(read.root)
    ]
    lines.extend("  %s: %s" % (_document(j), claimant(j.verdict)) for j in blocked)
    lines.append(
        "Pins made here are split from that instance's. Remove --ignore-claims (EXTRA_ARGS in the instance's config) "
        "to follow the claims again."
    )
    return "\n".join(lines)


def unusable_text(report: ClaimsUnusable) -> str:
    """The claims file that cannot be used and why."""
    return "%s cannot be used: %s" % (claims_file(report.root), report.reason)


@dataclass(frozen=True)
class ClaimsAtStart:
    """What claims make of a server start: the refusal (None to go on), warnings for stderr, notes for the startup
    log."""

    refusal: str | None
    warnings: tuple[str, ...]
    notes: tuple[str, ...]


def startup_claims(
    manuscript: Path,
    documents: Sequence[tuple[str, Path]],
    options: object,
    public_hosts: Sequence[tuple[str, int | None]],
) -> ClaimsAtStart:
    """The claims check of a server start (limn run and limn serve): the manuscript folder, the (key, file) documents
    it would serve, the parsed command line (its --instance-url and --ignore-claims, claims_flags) and its
    --public-host entries.

    A bad --instance-url is refused whether or not the repository has claims. A claims file that cannot be used is
    warned about and the start goes on as if no document were claimed: refusing would take the claimed instance down
    on its next restart over one bad commit. A document claimed by another instance refuses the start, or with
    ignore is warned about. Without a claims file nothing is said."""
    flags = claims_flags(options)
    own = own_addresses(flags.instance_url, public_hosts, ())
    match own:
        case ClaimsMalformed():
            return ClaimsAtStart(
                "limn: --instance-url %r is not an http(s) URL: %s" % (flags.instance_url, own.reason), (), ()
            )
        case OwnAddresses():
            pass
        case _:
            assert_never(own)
    report = read_claims(manuscript)
    match report:
        case NoRepository() | NoClaimsFile():
            return ClaimsAtStart(None, (), ())
        case ClaimsUnusable():
            warning = "limn: WARNING: %s. Starting as if no document were claimed - fix the file (format %s)." % (
                unusable_text(report),
                CLAIMS_FORMAT,
            )
            return ClaimsAtStart(None, (warning,), ())
        case ClaimsRead():
            judged = judge_all(report.claims, served_documents(report.root, documents), own)
        case _:
            assert_never(report)
    blocked = blocking(judged)
    note = "claims      %d of %d documents claimed by this instance (%s)" % (
        len(served_here(judged)),
        len(judged),
        claims_file(report.root),
    )
    if not blocked:
        return ClaimsAtStart(None, (), (note,))
    if flags.ignore:
        return ClaimsAtStart(None, (ignored_warning(report, blocked),), (note,))
    return ClaimsAtStart(refusal_message("start", report, blocked), (), ())


# ---------------------------------------------------------------- the instance manager's calls (instances.sh)


@dataclass
class Request:
    """One call from the instance manager: what to do (check, status, entry or hint), the manuscript folder, the
    (key, file) documents, this instance's tailnet URL and public hosts, the other instances on this machine (name,
    URL), the instance's name and label, the action a refusal names, and whether --ignore-claims is in effect."""

    what: str
    manuscript: Path
    documents: list[tuple[str, Path]]
    url: str | None
    public_hosts: list[tuple[str, int | None]]
    siblings: list[tuple[str, str]]
    name: str
    label: str
    action: str
    ignore: bool


COMMANDS = ("check", "status", "entry", "hint")
USAGE = (
    "usage: document_claims_service {check|status|entry|hint} --manuscript DIR [--doc KEY=FILE]... [--url URL] "
    "[--public-host NAME[:PORT],...]... [--sibling NAME=URL]... [--name NAME] [--label LABEL] [--action TEXT] "
    "[--ignore-claims]"
)


def _pair(value: str) -> tuple[str, str] | None:
    """KEY=VALUE as (key, value), or None without '=' or with an empty key."""
    key, sep, rest = value.partition("=")
    return (key, rest) if sep and key else None


def _hosts(value: str) -> list[tuple[str, int | None]]:
    """A PUBLIC_HOSTS value (NAME[:PORT], comma-separated) as (name, port or None); an entry with a bad port is left
    out (the config check refuses it before the server starts)."""
    out: list[tuple[str, int | None]] = []
    for item in value.split(","):
        name, sep, port = item.strip().rpartition(":")
        if not sep:
            name, port = item.strip(), ""
        if name and (not port or port.isdigit()):
            out.append((name, int(port) if port else None))
    return out


def parse_request(argv: Sequence[str]) -> Request | str:
    """The instance manager's arguments as a Request, or the usage error."""
    if not argv or argv[0] not in COMMANDS:
        return USAGE
    request = Request(argv[0], Path(), [], None, [], [], "", "", "start", False)
    manuscript: str | None = None
    rest = list(argv[1:])
    while rest:
        flag = rest.pop(0)
        if flag == "--ignore-claims":
            request.ignore = True
            continue
        if not rest:
            return "%s needs a value\n%s" % (flag, USAGE)
        value = rest.pop(0)
        pair = _pair(value)
        if flag == "--manuscript":
            manuscript = value
        elif flag == "--doc" and pair is not None:
            request.documents.append((pair[0], Path(pair[1])))
        elif flag == "--sibling" and pair is not None:
            request.siblings.append(pair)
        elif flag == "--url":
            request.url = value or None
        elif flag == "--public-host":
            request.public_hosts.extend(_hosts(value))
        elif flag == "--name":
            request.name = value
        elif flag == "--label":
            request.label = value
        elif flag == "--action":
            request.action = value
        else:
            return "bad argument %s %r\n%s" % (flag, value, USAGE)
    if not manuscript:
        return "--manuscript is required\n%s" % USAGE
    request.manuscript = Path(manuscript)
    return request


def check(request: Request, report: ClaimsReport, own: OwnAddresses) -> tuple[int, list[str]]:
    """`limn add|doc add|start`'s check: (exit status, lines for stderr). 1 refuses: a document another instance
    claims, or a claims file that cannot be used; with --ignore-claims both are warnings and the status is 0."""
    match report:
        case NoRepository() | NoClaimsFile():
            return 0, []
        case ClaimsUnusable():
            if request.ignore:
                return 0, ["limn: WARNING: %s. Going on with --ignore-claims." % unusable_text(report)]
            return 1, [
                "limn: refusing to %s: %s. Fix it (format %s, docs/handbook/api.md) or pass --ignore-claims."
                % (request.action, unusable_text(report), CLAIMS_FORMAT)
            ]
        case ClaimsRead():
            blocked = blocking(judge_all(report.claims, served_documents(report.root, request.documents), own))
        case _:
            assert_never(report)
    if not blocked:
        return 0, []
    if request.ignore:
        return 0, [ignored_warning(report, blocked)]
    return 1, [refusal_message(request.action, report, blocked)]


def status_lines(request: Request, report: ClaimsReport, own: OwnAddresses) -> list[str]:
    """`limn status`'s claims lines: where the claims are and, per document, who serves it."""
    match report:
        case NoRepository():
            return ["  claims       none (the manuscript is not in a git repository)"]
        case NoClaimsFile():
            return ["  claims       none (no %s)" % claims_file(report.root)]
        case ClaimsUnusable():
            return ["  claims       %s" % unusable_text(report)]
        case ClaimsRead():
            judged = judge_all(report.claims, served_documents(report.root, request.documents), own)
        case _:
            assert_never(report)
    lines = [
        "  claims       %s%s" % (claims_file(report.root), " (ignored: --ignore-claims)" if request.ignore else "")
    ]
    lines.extend(
        "    %-10s %s" % (j.document.key, claimant(j.verdict) if j.document.path else "outside the repository")
        for j in judged
    )
    if not own.origins:
        lines.append("    (this instance's URL is unknown - no tailnet name - so no claim can name it)")
    return lines


def _entry_json(origin: Origin, label: str, documents: Sequence[DocumentPath]) -> dict[str, object]:
    """One instances entry as the file holds it."""
    entry: dict[str, object] = {"url": origin_text(origin)}
    if label:
        entry["label"] = label
    entry["documents"] = list(documents)
    return entry


def _dumped(value: object) -> list[str]:
    """A JSON value as indented lines."""
    return json.dumps(value, indent=2, ensure_ascii=False).splitlines()


def entry_lines(request: Request, report: ClaimsReport, own: OwnAddresses) -> list[str]:
    """`limn snippet`'s claim block: the whole file when there is none, the entry or documents to add when there is,
    or why there is nothing to add. Nothing outside a repository."""
    head = "--- Claim in .limn/claims.json (limn snippet %s) ---" % request.name
    origin = parse_origin(request.url or "")
    match origin:
        case ClaimsMalformed():
            mine = None
        case Origin():
            mine = origin
        case _:
            assert_never(origin)
    match report:
        case NoRepository():
            return []
        case ClaimsUnusable():
            return [head, "%s - fix it, then run limn snippet %s again." % (unusable_text(report), request.name), "---"]
        case NoClaimsFile() | ClaimsRead():
            pass
        case _:
            assert_never(report)
    if mine is None:
        return [
            head,
            "This instance's tailnet URL is unknown (is tailscale up?) - run limn snippet %s again once it is."
            % request.name,
            "---",
        ]
    match report:
        case NoClaimsFile():
            paths = [d.path for d in served_documents(report.root, request.documents) if d.path]
            if not paths:
                return [head, "None of this instance's documents is in the repository %s." % report.root, "---"]
            whole = {"format": CLAIMS_FORMAT, "instances": [_entry_json(mine, request.label, paths)]}
            return [
                "--- Claim: commit this as %s (limn snippet %s) ---" % (claims_file(report.root), request.name),
                *_dumped(whole),
                "---",
            ]
        case ClaimsRead():
            judged = judge_all(report.claims, served_documents(report.root, request.documents), own)
        case _:
            assert_never(report)
    lines = [head]
    blocked = blocking(judged)
    if blocked:
        lines.append("Another instance claims these documents; this instance cannot serve them:")
        lines.extend("  %s: %s" % (_document(j), claimant(j.verdict)) for j in blocked)
    paths = claimable(judged)
    existing = report.claims.entry_at(mine)
    if not paths and not blocked:
        lines.append(
            "%s already claims every document of this instance for %s." % (claims_file(report.root), origin_text(mine))
        )
    elif paths and existing is not None:
        lines.append("Add to the documents of the %s entry in %s:" % (origin_text(mine), claims_file(report.root)))
        lines.extend(_dumped(list(paths)))
    elif paths:
        lines.append('Add this entry to "instances" in %s:' % claims_file(report.root))
        lines.extend(_dumped(_entry_json(mine, request.label, paths)))
    lines.append("---")
    return lines


def hint_line(request: Request, report: ClaimsReport, own: OwnAddresses) -> list[str]:
    """`limn add`'s one line: commit the claim, when the repository's file does not yet name every document of this
    instance and nothing blocks it. Nothing otherwise."""
    if not request.url:
        return []
    match report:
        case NoRepository() | ClaimsUnusable():
            return []
        case NoClaimsFile():
            paths = [d.path for d in served_documents(report.root, request.documents) if d.path]
        case ClaimsRead():
            judged = judge_all(report.claims, served_documents(report.root, request.documents), own)
            paths = [] if blocking(judged) else list(claimable(judged))
        case _:
            assert_never(report)
    if not paths:
        return []
    return [
        "claim   commit this instance's entry to %s (the claim below) so no other Limn instance serves these documents"
        % claims_file(report.root)
    ]


def command(argv: Sequence[str]) -> int:
    """The instance manager's entry: `check` (exit 1 refuses, the message on stderr), `status`, `entry` and `hint`
    (lines on stdout, exit 0). A usage error is exit 2."""
    request = parse_request(argv)
    match request:
        case str():
            print("limn: %s" % request, file=sys.stderr)
            return 2
        case Request():
            pass
        case _:
            assert_never(request)
    own = own_addresses(request.url, request.public_hosts, request.siblings)
    match own:
        case ClaimsMalformed():
            print("limn: this instance's URL %r is not an http(s) URL: %s" % (request.url, own.reason), file=sys.stderr)
            return 2
        case OwnAddresses():
            pass
        case _:
            assert_never(own)
    report = read_claims(request.manuscript)
    if request.what == "check":
        status, lines = check(request, report, own)
        for line in lines:
            print(line, file=sys.stderr)
        return status
    if request.what == "status":
        lines = status_lines(request, report, own)
    elif request.what == "entry":
        lines = entry_lines(request, report, own)
    else:
        lines = hint_line(request, report, own)
    for line in lines:
        print(line)
    return 0
