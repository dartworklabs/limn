"""Document claims at a start (docs/adr/0058-document-claims.md): find the `.limn/claims.json` of the repository that
holds each document, read it, judge the documents a start would serve, and say what that means - for the server
(startup_claims) and for the instance manager, which calls `command` through document_claims_application (`limn add`,
`limn doc add`, `limn start`, `limn status`, `limn snippet`, and the question whether any claims file is there, which
`limn run` and those commands ask before they ask tailscale for this machine's tailnet name).

A document is its repository and its path below that repository's root. The root is the nearest folder at or above
the resolved document file that holds a repository's `.git` (a folder with a HEAD in a clone, a `gitdir:` file in a
worktree or submodule), so a document in a submodule is judged by the submodule's claims even when the manuscript is
the superproject. git itself is not asked: another account's checkout is exactly the case claims are for, and there
git refuses the repository as of dubious ownership. A claims file is read like a manuscript file
(limn.platform.files.read_file_bounded: no symlink on the way, a regular file, a bounded read). No repository or no
file means no claims, and a start goes on as before. A file that cannot be used refuses the instance manager's
commands (a new instance is not made while the claims cannot be checked) but only warns the server, which may be the
claimed instance itself.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.administration.document_claims_parse import (
    CLAIMS_FORMAT,
    CLAIMS_MAX_BYTES,
    ClaimsMalformed,
    claims_flags,
    document_flags,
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
    blocks,
    claimable,
    here,
    judge_all,
)
from limn.platform.files import BoundedBytes, FileAbsent, OverLimit, ReadRefused, listed_path, read_file_bounded
from limn.platform.never import assert_never
from limn.platform.text import same_name
from limn.runtime.args import ServeOptions, serve_parser
from limn.runtime.config import AccessOptions
from limn.runtime.startup import StartupRefused, access_options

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
    starts with `gitdir:` (a worktree or submodule). A stray empty `.git` is passed over, as git passes over it. A `.git`
    folder or file this account may not look into counts, whether it is closed itself or a folder above it is: another
    account closed it, and a stray one needs no closing."""
    dot_git = folder / ".git"
    if os.path.isdir(dot_git):
        try:
            os.lstat(dot_git / "HEAD")
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    found = read_file_bounded(dot_git, 4096)
    match found:
        case BoundedBytes():
            return found.data.startswith(b"gitdir:")
        case ReadRefused():
            return os.path.isfile(dot_git) and not os.path.islink(dot_git)
        case FileAbsent() | OverLimit():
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


def read_root(root: Path) -> NoClaimsFile | ClaimsUnusable | ClaimsRead:
    """What the repository at `root` declares: no file, a file that cannot be used (it cannot be read, is over
    CLAIMS_MAX_BYTES or breaks the format), or the claims."""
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


def read_claims(folder: Path) -> ClaimsReport:
    """What the repository holding `folder` declares (read_root), or NoRepository when no repository holds it."""
    root = repository_root(folder.expanduser().resolve())
    return NoRepository() if root is None else read_root(root)


def claims_file(root: Path) -> Path:
    """Where the repository at `root` keeps its claims."""
    return root / CLAIMS_FILE


@dataclass(frozen=True)
class Repository:
    """A repository that holds documents of a start: what its root declares, and those documents, each named by its
    path below that root (NoRepository: documents in no repository, with no path)."""

    report: ClaimsReport
    documents: tuple[ServedDocument, ...]


def repositories(manuscript: Path, documents: Sequence[tuple[str, Path]]) -> tuple[Repository, ...]:
    """The (key, file) documents of a start grouped by the repository that holds each file: the nearest repository
    at or above the resolved file's folder (repository_root). So a document in a submodule or a nested repository is
    named relative to that repository and judged by its claims file, whichever folder is the manuscript. Each root's
    file is read once, and the groups keep the order of their first document. Without documents: the manuscript's
    repository, with none."""
    if not documents:
        return (Repository(read_claims(manuscript), ()),)
    roots: list[Path | None] = []
    grouped: dict[Path | None, list[tuple[str, Path]]] = {}
    for key, file in documents:
        real = file.expanduser().resolve()
        root = repository_root(real.parent)
        if root not in grouped:
            roots.append(root)
            grouped[root] = []
        grouped[root].append((key, real))
    return tuple(_repository(root, grouped[root]) for root in roots)


def _repository(root: Path | None, documents: Sequence[tuple[str, Path]]) -> Repository:
    """The repository at root (None: no repository) with its (key, resolved file) documents."""
    if root is None:
        return Repository(NoRepository(), tuple(ServedDocument(DocumentKey(key), None) for key, _ in documents))
    report = read_root(root)
    match report:
        case ClaimsRead(claims=claims):
            claimed = [path for claim in claims.instances for path in claim.documents]
        case NoClaimsFile() | ClaimsUnusable():
            claimed = []
        case _:
            assert_never(report)
    return Repository(report, tuple(ServedDocument(DocumentKey(k), _path_of(f, root, claimed)) for k, f in documents))


def _path_of(real: Path, root: Path, claimed: Sequence[DocumentPath]) -> DocumentPath:
    """The path of the document file real below the repository root, as the claims file names it. A claim typed composed
    (NFC) is one for the file the disk holds taken apart (NFD), and the other way round, unless the disk has a file of
    the claim's own spelling, which is another document (limn.platform.files.listed_path). Without such a claim, the
    path the folders list."""
    path = listed_path(root, real.relative_to(root))
    alike = (name for name in claimed if same_name(name, path.as_posix()) and listed_path(root, Path(name)) == path)
    return min(alike, key=lambda name: (name != path.as_posix(), name), default=DocumentPath(path.as_posix()))


@dataclass(frozen=True)
class Found:
    """A document of a start, judged by the claims of the repository at `root`."""

    root: Path
    judged: Judged


def judged_in(repos: Sequence[Repository], own: OwnAddresses) -> tuple[Found, ...]:
    """Every document of a repository whose claims were read, with its verdict, in order."""
    out: list[Found] = []
    for repo in repos:
        report = repo.report
        match report:
            case ClaimsRead():
                out.extend(Found(report.root, j) for j in judge_all(report.claims, repo.documents, own))
            case NoRepository() | NoClaimsFile() | ClaimsUnusable():
                pass
            case _:
                assert_never(report)
    return tuple(out)


def unusable_files(repos: Sequence[Repository]) -> tuple[ClaimsUnusable, ...]:
    """The claims files of the start's repositories that cannot be used, in order."""
    out: list[ClaimsUnusable] = []
    for repo in repos:
        report = repo.report
        match report:
            case ClaimsUnusable():
                out.append(report)
            case NoRepository() | NoClaimsFile() | ClaimsRead():
                pass
            case _:
                assert_never(report)
    return tuple(out)


def claims_present(repos: Sequence[Repository]) -> bool:
    """Whether a repository of the start has a claims file, usable or not - when none has, the start needs no
    address."""
    for repo in repos:
        report = repo.report
        match report:
            case ClaimsUnusable() | ClaimsRead():
                return True
            case NoRepository() | NoClaimsFile():
                pass
            case _:
                assert_never(report)
    return False


def _blocking(found: Sequence[Found]) -> tuple[Found, ...]:
    """The documents whose verdict stops the start, in order (a start is refused when any is - all of it)."""
    return tuple(f for f in found if blocks(f.judged.verdict))


def _files(found: Sequence[Found]) -> list[Path]:
    """The claims files that judged the documents, each once, in order."""
    out: list[Path] = []
    for f in found:
        if claims_file(f.root) not in out:
            out.append(claims_file(f.root))
    return out


def public_origins(public_hosts: Sequence[tuple[str, int | None]]) -> tuple[Origin, ...]:
    """The https origins of --public-host entries (name, port or None for 443), in order, as the access checks take
    them. A name that is not a valid host is left out."""
    out: list[Origin] = []
    for name, port in public_hosts:
        host = parse_host(name)
        if host is not None and Origin("https", host, Port(port or 443)) not in out:
            out.append(Origin("https", host, Port(port or 443)))
    return tuple(out)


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


def claim_origin(instance_url: str | None, public_hosts: Sequence[tuple[str, int | None]]) -> Origin | None:
    """The address this instance's claim entry names: its URL (the tailnet URL, or --instance-url), or else its first
    public host - an instance reached only through a public proxy claims by that name. None without either."""
    if instance_url:
        own = parse_origin(instance_url)
        match own:
            case Origin():
                return own
            case ClaimsMalformed():
                pass
            case _:
                assert_never(own)
    hosts = public_origins(public_hosts)
    return hosts[0] if hosts else None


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


def _listed(found: Sequence[Found]) -> tuple[str, list[str]]:
    """How a message names judged documents: ' in <file>' for its first line when one claims file judged them all
    (else nothing), and a line per document - its path below its repository and its key, then the file that judged
    it when there are several, then who serves it."""
    files = _files(found)
    one = len(files) == 1
    lines = [
        "  %s (%s)%s: %s"
        % (
            f.judged.document.path or "(outside the repository)",
            f.judged.document.key,
            "" if one else " in %s" % claims_file(f.root),
            claimant(f.judged.verdict),
        )
        for f in found
    ]
    return (" in %s" % files[0] if one else ""), lines


def refusal_message(action: str, blocked: Sequence[Found]) -> str:
    """Why `action` (start, add 'name', ...) is refused, and what to do instead: each blocked document with the
    instance that claims it, then the way forward for a document claimed elsewhere and for one claimed by another
    instance on this machine."""
    where, documents = _listed(blocked)
    lines = [
        "limn: refusing to %s: %s claimed by another Limn instance%s:"
        % (action, "a document is" if len(blocked) == 1 else "%d documents are" % len(blocked), where),
        *documents,
        "One document is served by one Limn instance.",
    ]
    advice: list[str] = []
    for f in blocked:
        verdict = f.judged.verdict
        match verdict:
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
                    % (origin_text(verdict.claim.origin), verdict.claim.origin.port)
                )
            case ClaimedOnThisMachine():
                line = "Use instance '%s' instead (limn start %s)." % (verdict.sibling, verdict.sibling)
            case ClaimedHere() | Unclaimed():
                continue
            case _:
                assert_never(verdict)
        if line not in advice:
            advice.append(line)
    lines.extend(advice)
    lines.append("--ignore-claims %s anyway." % ("starts" if action.startswith("start") else "goes on"))
    return "\n".join(lines)


def ignored_warning(blocked: Sequence[Found]) -> str:
    """The loud warning of a start that goes on with --ignore-claims although another instance claims documents."""
    where, documents = _listed(blocked)
    return "\n".join(
        [
            "limn: WARNING: --ignore-claims: serving documents another Limn instance claims%s:" % where,
            *documents,
            "Pins made here are split from that instance's. Remove --ignore-claims (EXTRA_ARGS in the instance's "
            "config) to follow the claims again.",
        ]
    )


def unusable_text(report: ClaimsUnusable) -> str:
    """The claims file that cannot be used and why."""
    return "%s cannot be used: %s" % (claims_file(report.root), report.reason)


# The exit status of a server start refused because another instance claims a document: not 1, so a service manager
# can tell it from a failure a restart may cure - limn@.service names it in RestartPreventExitStatus, and the unit
# stops, failed, with the refusal in its log, instead of restarting into it every few seconds. 78 is EX_CONFIG
# (sysexits.h): the claim is configuration, in the repository. Only a server that knows every address it is served
# at exits 78. One published on the tailnet whose tailnet URL is not known at this start (tailscale has not answered
# on this machine yet), or one that knows no address at all, exits 1 instead: the claim may name an address of its
# own it cannot see yet, and the unit's restart brings it up once limn run knows the name.
CLAIMS_REFUSED_STATUS = 78


@dataclass(frozen=True)
class ClaimsAtStart:
    """What claims make of a server start: the refusal (None to go on), warnings for stderr, notes for the startup
    log, and the exit status of the refusal (CLAIMS_REFUSED_STATUS for a document claimed by another instance, when
    this server knows every address it is served at)."""

    refusal: str | None
    warnings: tuple[str, ...]
    notes: tuple[str, ...]
    status: int = 1


def startup_claims(
    manuscript: Path,
    documents: Sequence[tuple[str, Path]],
    options: object,
    public_hosts: Sequence[tuple[str, int | None]],
    on_tailnet: bool,
) -> ClaimsAtStart:
    """The claims check of a server start (limn run and limn serve): the manuscript folder, the (key, file) documents
    it would serve, the parsed command line (its --instance-url and --ignore-claims, claims_flags), its --public-host
    entries, and whether it is published on the tailnet (--auth tailscale: its tailnet URL is then an address of its
    own, known only when --instance-url gives it). Each document is judged by the claims of the repository that holds
    it (repositories).

    A bad --instance-url is refused whether or not a repository has claims. A claims file that cannot be used is
    warned about and the start goes on as if that file claimed nothing: refusing would take the claimed instance down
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
    repos = repositories(manuscript, documents)
    warnings = tuple(
        "limn: WARNING: %s. Starting as if it claimed no document - fix the file (format %s)."
        % (unusable_text(report), CLAIMS_FORMAT)
        for report in unusable_files(repos)
    )
    found = judged_in(repos, own)
    if not found:
        return ClaimsAtStart(None, warnings, ())
    note = "claims      %d of %d documents claimed by this instance (%s)" % (
        sum(1 for f in found if here(f.judged.verdict)),
        len(found),
        ", ".join(str(file) for file in _files(found)),
    )
    blocked = _blocking(found)
    if not blocked:
        return ClaimsAtStart(None, warnings, (note,))
    if flags.ignore:
        return ClaimsAtStart(None, (*warnings, ignored_warning(blocked)), (note,))
    every_address_known = bool(own.origins) and (flags.instance_url is not None or not on_tailnet)
    status = CLAIMS_REFUSED_STATUS if every_address_known else 1
    return ClaimsAtStart(refusal_message("start", blocked), warnings, (), status)


# ---------------------------------------------------------------- the instance manager's calls (instances.sh)


@dataclass(frozen=True)
class DocumentArgs:
    """The document arguments of a server command line: its --manuscript (resolved, as the server resolves it), its
    --doc values, its --main and its --doc-build values (a figure document with a build command is served before its
    map exists, docs/adr/0059-figure-document-builds.md D8)."""

    manuscript: Path
    specs: tuple[str, ...]
    main: str | None
    builds: tuple[str, ...] = ()


@dataclass(frozen=True)
class ServerFlags:
    """What the server arguments limn run builds from a config say about claims: their documents (or why the server
    would refuse the arguments), their --instance-url (None when not given), their --public-host entries, and whether
    they hold --ignore-claims."""

    documents: DocumentArgs | StartupRefused
    instance_url: str | None
    public_hosts: tuple[tuple[str, int | None], ...]
    ignore: bool


def server_flags(argv: Sequence[str]) -> ServerFlags:
    """The claims flags of the server arguments of an instance - everything limn run passes the server: --manuscript,
    the documents of DOCS (with a --doc-build for each entry of DOC_BUILDS) or MAIN, the access flags (PUBLIC_HOSTS
    among them) and EXTRA_ARGS split as limn run splits it, so a --doc or --public-host there counts - read by the
    server's own parser and access rules (limn.runtime.args.serve_parser, limn.runtime.startup.access_options): the
    instance manager sees the documents and addresses the server will. Arguments that server would refuse give no
    documents and no flags: it does not start."""
    parser = serve_parser("", "", "")
    options = ServeOptions("")
    options.instance_url = None  # not the environment's $LIMN_INSTANCE_URL: only one in the arguments counts here
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            parsed, _unknown = parser.parse_known_args(list(argv), options)
    except SystemExit:
        return ServerFlags(StartupRefused("the server would refuse its arguments"), None, (), False)
    flags = claims_flags(parsed)
    access = access_options(parsed)
    match access:
        case StartupRefused():
            return ServerFlags(access, None, (), False)
        case AccessOptions():
            given = document_flags(parsed)
            documents = DocumentArgs(
                Path(given.manuscript).expanduser().resolve(), given.docs, given.main, given.builds
            )
            return ServerFlags(documents, flags.instance_url, access.public_hosts, flags.ignore)
        case _:
            assert_never(access)


@dataclass
class Request:
    """One call from the instance manager: what to do (check, status, entry, hint or present), this instance's tailnet
    URL (given only when the instance is published on the tailnet), its server arguments (server_flags), the other
    instances on this machine (name, URL), the instance's name and label, the action a refusal names, and whether
    --ignore-claims was given now."""

    what: str
    url: str | None
    server_args: list[str]
    siblings: list[tuple[str, str]]
    name: str
    label: str
    action: str
    ignore: bool


COMMANDS = ("check", "status", "entry", "hint", "present", "address")
USAGE = (
    "usage: document_claims_application {check|status|entry|hint|present|address} [--server-arg ARG]... [--url URL] "
    "[--sibling NAME=URL]... [--name NAME] [--label LABEL] [--action TEXT] [--ignore-claims]"
)


def _pair(value: str) -> tuple[str, str] | None:
    """KEY=VALUE as (key, value), or None without '=' or with an empty key."""
    key, sep, rest = value.partition("=")
    return (key, rest) if sep and key else None


def parse_request(argv: Sequence[str]) -> Request | str:
    """The instance manager's arguments as a Request, or the usage error."""
    if not argv or argv[0] not in COMMANDS:
        return USAGE
    request = Request(argv[0], None, [], [], "", "", "start", False)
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
        if flag == "--sibling" and pair is not None:
            request.siblings.append(pair)
        elif flag == "--url":
            request.url = value or None
        elif flag == "--server-arg":
            request.server_args.append(value)
        elif flag == "--name":
            request.name = value
        elif flag == "--label":
            request.label = value
        elif flag == "--action":
            request.action = value
        else:
            return "bad argument %s %r\n%s" % (flag, value, USAGE)
    return request


def check(request: Request, repos: Sequence[Repository], own: OwnAddresses) -> tuple[int, list[str]]:
    """`limn add|doc add|start`'s check: (exit status, lines for stderr). 1 refuses: a claims file that cannot be
    used, or a document another instance claims; with --ignore-claims both are warnings and the status is 0."""
    bad = unusable_files(repos)
    if bad and not request.ignore:
        return 1, [
            "limn: refusing to %s: %s. Fix it (format %s, docs/handbook/api.md) or pass --ignore-claims."
            % (request.action, unusable_text(report), CLAIMS_FORMAT)
            for report in bad
        ]
    lines = ["limn: WARNING: %s. Going on with --ignore-claims." % unusable_text(report) for report in bad]
    blocked = _blocking(judged_in(repos, own))
    if not blocked:
        return 0, lines
    if request.ignore:
        return 0, [*lines, ignored_warning(blocked)]
    return 1, [refusal_message(request.action, blocked)]


def status_lines(request: Request, repos: Sequence[Repository], own: OwnAddresses) -> list[str]:
    """`limn status`'s claims lines: for each repository that holds documents, where its claims are and, per document,
    who serves it. With several repositories each line names its documents."""
    many = len(repos) > 1
    lines: list[str] = []
    read = False
    for repo in repos:
        keys = (": " + ", ".join(d.key for d in repo.documents)) if many and repo.documents else ""
        report = repo.report
        match report:
            case NoRepository():
                lines.append("  claims       none (not in a git repository)%s" % keys)
            case NoClaimsFile():
                lines.append("  claims       none (no %s)%s" % (claims_file(report.root), keys))
            case ClaimsUnusable():
                lines.append("  claims       %s%s" % (unusable_text(report), keys))
            case ClaimsRead():
                read = True
                ignored = " (ignored: --ignore-claims)" if request.ignore else ""
                lines.append("  claims       %s%s" % (claims_file(report.root), ignored))
                lines.extend(
                    "    %-10s %s" % (j.document.key, claimant(j.verdict))
                    for j in judge_all(report.claims, repo.documents, own)
                )
            case _:
                assert_never(report)
    if read and not own.origins:
        lines.append("    (this instance has no URL - no tailnet name and no public host - so no claim can name it)")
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


def _own_entry(claims: DocumentClaims, own: OwnAddresses) -> InstanceClaim | None:
    """The claims file's entry that already names an address of this instance, if any: the one limn snippet extends."""
    return next((c for c in claims.instances if c.origin in own.origins), None)


def address_of(repos: Sequence[Repository], own: OwnAddresses, mine: Origin | None) -> Origin | None:
    """The address limn snippet gives agents, the one its claim names: the URL of the entry it extends (the first
    repository whose claims file already names an address of this instance), else `mine` (claim_origin)."""
    for repo in repos:
        report = repo.report
        match report:
            case ClaimsRead():
                existing = _own_entry(report.claims, own)
                if existing is not None:
                    return existing.origin
            case NoRepository() | NoClaimsFile() | ClaimsUnusable():
                continue
            case _:
                assert_never(report)
    return mine


def _claim_block(
    request: Request,
    report: NoClaimsFile | ClaimsRead,
    documents: Sequence[ServedDocument],
    own: OwnAddresses,
    mine: Origin,
) -> list[str]:
    """The claim block for one repository: without a claims file, the whole file to commit; with one, what this
    instance's entry needs or why nothing. The entry is the one already naming an address of this instance, or else a
    new one for `mine`."""
    match report:
        case NoClaimsFile():
            paths = [d.path for d in documents if d.path]
            whole = {"format": CLAIMS_FORMAT, "instances": [_entry_json(mine, request.label, paths)]}
            return [
                "--- Claim: commit this as %s (limn snippet %s) ---" % (claims_file(report.root), request.name),
                *_dumped(whole),
                "---",
            ]
        case ClaimsRead():
            pass
        case _:
            assert_never(report)
    judged = judge_all(report.claims, documents, own)
    existing = _own_entry(report.claims, own)
    target = existing.origin if existing is not None else mine
    file = claims_file(report.root)
    lines = ["--- Claim in .limn/claims.json (limn snippet %s) ---" % request.name]
    blocked = [j for j in judged if blocks(j.verdict)]
    if blocked:
        lines.append("Another instance claims these documents; this instance cannot serve them:")
        lines.extend("  %s (%s): %s" % (j.document.path, j.document.key, claimant(j.verdict)) for j in blocked)
    paths = claimable(judged)
    if not paths and not blocked:
        lines.append("%s already claims every document of this instance for %s." % (file, origin_text(target)))
    elif paths and existing is not None:
        lines.append("Add to the documents of the %s entry in %s:" % (origin_text(target), file))
        lines.extend(_dumped(list(paths)))
    elif paths:
        lines.append('Add this entry to "instances" in %s:' % file)
        lines.extend(_dumped(_entry_json(target, request.label, paths)))
    lines.append("---")
    return lines


def entry_lines(request: Request, repos: Sequence[Repository], own: OwnAddresses, mine: Origin | None) -> list[str]:
    """`limn snippet`'s claim blocks, one per repository that holds documents (_claim_block). `mine` is the address
    a new entry names (claim_origin); without one, a block says how to get one. Nothing for documents in no
    repository."""
    head = "--- Claim in .limn/claims.json (limn snippet %s) ---" % request.name
    lines: list[str] = []
    for repo in repos:
        report = repo.report
        match report:
            case NoRepository():
                continue
            case ClaimsUnusable():
                lines.extend(
                    [
                        head,
                        "%s - fix it, then run limn snippet %s again." % (unusable_text(report), request.name),
                        "---",
                    ]
                )
            case NoClaimsFile() | ClaimsRead():
                if mine is not None:
                    lines.extend(_claim_block(request, report, repo.documents, own, mine))
                elif head not in lines:
                    lines.extend(
                        [
                            head,
                            "This instance has no URL to claim with - no tailnet name (is tailscale up?) and no public "
                            "host (PUBLIC_HOSTS) - run limn snippet %s again once it has one." % request.name,
                            "---",
                        ]
                    )
            case _:
                assert_never(report)
    return lines


def hint_line(repos: Sequence[Repository], own: OwnAddresses, mine: Origin | None) -> list[str]:
    """`limn add`'s lines: commit the claim, for each repository whose file does not yet name every document of this
    instance and where nothing blocks it. Nothing without an address to claim with."""
    if mine is None:
        return []
    lines: list[str] = []
    for repo in repos:
        report = repo.report
        match report:
            case NoRepository() | ClaimsUnusable():
                continue
            case NoClaimsFile():
                paths = [d.path for d in repo.documents if d.path]
                root = report.root
            case ClaimsRead():
                judged = judge_all(report.claims, repo.documents, own)
                paths = [] if any(blocks(j.verdict) for j in judged) else list(claimable(judged))
                root = report.root
            case _:
                assert_never(report)
        if paths:
            lines.append(
                "claim   commit this instance's entry to %s (the claim below) so no other Limn instance serves "
                "these documents" % claims_file(root)
            )
    return lines


# The served documents of a manuscript folder, --doc values, --main and --doc-build values, picked by the server's own
# rules, or why the server would refuse them (document_claims_application passes serve_documents.pick_documents with
# served_files).
DocumentsOf = Callable[[Path, Sequence[str], str | None, Sequence[str]], "list[tuple[str, Path]] | StartupRefused"]


def served_repositories(flags: ServerFlags, documents_of: DocumentsOf) -> tuple[Repository, ...] | StartupRefused:
    """The repositories of the documents the server arguments serve (repositories), or why the server would not start
    with them - then it serves nothing, and no claim concerns it."""
    given = flags.documents
    match given:
        case StartupRefused():
            return given
        case DocumentArgs():
            pass
        case _:
            assert_never(given)
    served = documents_of(given.manuscript, given.specs, given.main, given.builds)
    match served:
        case StartupRefused():
            return served
        case list():
            return repositories(given.manuscript, served)
        case _:
            assert_never(served)


def command(argv: Sequence[str], documents_of: DocumentsOf) -> int:
    """The instance manager's entry: `check` (exit 1 refuses, the message on stderr), `status`, `entry` and `hint`
    (lines on stdout, exit 0), `present` (exit 0 when a repository of the documents has a claims file, 1 when none
    has), `address` (the URL limn snippet's claim names and gives agents, address_of - or nothing). The documents are those the server arguments (--server-arg, everything limn run passes) serve, picked by
    documents_of; arguments the server would refuse serve none. A usage error is exit 2."""
    request = parse_request(argv)
    match request:
        case str():
            print("limn: %s" % request, file=sys.stderr)
            return 2
        case Request():
            pass
        case _:
            assert_never(request)
    flags = server_flags(request.server_args)
    url = flags.instance_url or request.url
    mine = claim_origin(url, flags.public_hosts)
    repos = served_repositories(flags, documents_of)
    match repos:
        case StartupRefused():
            if request.what == "status":
                print("  claims       not read - limn run would not start: %s" % repos.message)
            if request.what == "address" and mine is not None:
                print(origin_text(mine))
            return 1 if request.what == "present" else 0
        case tuple():
            pass
        case _:
            assert_never(repos)
    if request.what == "present":
        return 0 if claims_present(repos) else 1
    own = own_addresses(url, flags.public_hosts, request.siblings)
    match own:
        case ClaimsMalformed():
            print("limn: this instance's URL %r is not an http(s) URL: %s" % (url, own.reason), file=sys.stderr)
            return 2
        case OwnAddresses():
            pass
        case _:
            assert_never(own)
    request.ignore = request.ignore or flags.ignore
    if request.what == "address":
        address = address_of(repos, own, mine)
        if address is not None:
            print(origin_text(address))
        return 0
    if request.what == "check":
        status, lines = check(request, repos, own)
        for line in lines:
            print(line, file=sys.stderr)
        return status
    if request.what == "status":
        lines = status_lines(request, repos, own)
    elif request.what == "entry":
        lines = entry_lines(request, repos, own, mine)
    else:
        lines = hint_line(repos, own, mine)
    for line in lines:
        print(line)
    return 0
