"""Shared startup rules of `limn serve`: access, ports, state, branding, and reports.

The composition root (server.start) runs the steps in order and makes the run settings (limn.runtime.config.RunConfig) from
their answers; this module decides and never reads C or imports server.py (src/limn/runtime/tests/test_startup.py checks). A step that cannot go on returns a
StartupRefused instead of ending the process - server.serve() is the one place that exits (coding rule R3).

- Access (a security boundary, docs/adr/0002-access-control.md): access_options() turns the access flags into an
  AccessOptions or the refusal. The rule: bind loopback by default; a non-loopback --bind only with --auth
  trusted-proxy or an explicit --i-know-this-is-insecure; the deprecated headerless loopback agent only under tailscale
  on a loopback bind. access_log_lines() is the startup log about the result.
- Documents: administration/serve_documents.py owns --doc and --main selection and builds document values.
  This module still owns the state folder (state_dir, state_placement), what a killed run left in it
  (drop_unfinished_writes) and people.json permissions.
- The port: a free one (free_port), whether --port can be listened on (probe_port), and the one line for one that
  cannot (listen_refusal).
- The instance label and accent (default_label, clean_label, run_label, run_accent), and the startup summary.
- The package version --version and GET /api/version report (app_version): the one this process loaded at start.

The probes (free_port, probe_port, git_remote_url, tighten_state_perms) touch only what their arguments name.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from limn.platform.files import in_state_folder, state_in_tree, store_lock, unfinished_writes
from limn.platform.git import run_git
from limn.platform.text import is_utf8, name_fault, truncate_quote
from limn.runtime.config import ACCENT_PALETTE, AccessOptions as AccessOptions, RunConfig
from limn.security.access import (
    AUTH_PROVIDERS,
    HEADER_NAME_RE,
    LOOPBACK_AGENT_DEPRECATION,
    AuthProvider,
    is_auth_provider,
    is_loopback_bind,
    local_owner_actor,
    parse_networks,
    parse_public_hosts,
    valid_login,
)
from limn.security.values import ManagedAccess

APP_NAME = "limn"
# Label shown so tabs don't get confused when multiple manuscript viewers are open at once (§Running multiple manuscript instances at once).
# The length cap is a safeguard so the tool bar / tab title doesn't grow unbounded from one long paper name.
LABEL_MAX = 40
ACCENT_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def read_version() -> str:
    """The package version in src/limn/__init__.py beside this module (__version__), or "0+unknown" when that file
    cannot be read or has none. Reads the package-root file rather than importing the package, so it gives the same value
    whether the server is imported as a module (python -m limn.server) or run directly by file path
    (python .../limn/server.py)."""
    try:
        m = re.search(
            r'^__version__\s*=\s*["\']([^"\']+)["\']',
            (Path(__file__).resolve().parents[1] / "__init__.py").read_text(encoding="utf-8"),
            re.M,
        )
    except OSError:
        m = None
    return m.group(1) if m else "0+unknown"


# Read once, when the process loads this module at start: the version of the code this process runs. A checkout pulled
# or an install upgraded under a running server changes the file but not the code in memory, so reading it per request
# would name code that is not running (dartworklabs/limn#415).
LOADED_VERSION = read_version()


def app_version() -> str:
    """The version this process loaded (LOADED_VERSION) - what --version and GET /api/version report. It does not follow
    the file afterwards: only a restart runs the code on disk, and only then does the answer change."""
    return LOADED_VERSION


class StartupRefused(NamedTuple):
    """Why the server does not start: the message main() prints to stderr, and the status it then exits with - 1, or
    a status of its own where a service manager must not restart into the same refusal (a document claimed by another
    instance: limn.administration.document_claims_service.CLAIMS_REFUSED_STATUS)."""

    message: str
    status: int = 1


class PortTaken(StartupRefused):
    """The refusal of a port another process listens on - the one a run that chose the port itself answers by taking
    the next free one."""


# ---------------------------------------------------------------- access (docs/adr/0002-access-control.md)


def access_options(a: argparse.Namespace) -> AccessOptions | StartupRefused:
    """The access options (--auth, tokens/loopback agent, --bind, proxy, members) of a parsed `limn serve` command
    line, or the refusal with a clear message for a refused combination - main() stops before any build, so a
    misconfigured unit fails fast. The checks run in a fixed order, which decides the message of a line with several
    faults: --auth (argparse's choices already hold it to AUTH_PROVIDERS; checked again here, where the text becomes an
    AuthProvider, for a namespace built some other way), --bind, the non-loopback bind, --agent-loopback, --tailnet-agent, --public-host/--trusted-proxies, the
    proxy header names, --local-user.

    Rules: a non-loopback --bind needs --auth trusted-proxy or --i-know-this-is-insecure. The headerless loopback agent
    exists only under tailscale on a loopback bind; asking for it (--agent-loopback) anywhere else refuses to start."""
    auth = a.auth or "tailscale"
    if not is_auth_provider(auth):
        return StartupRefused("--auth takes one of %s: %r" % (", ".join(AUTH_PROVIDERS), auth))
    bind = a.bind or "127.0.0.1"
    try:
        loop_bind = is_loopback_bind(bind)
    except ValueError:
        return StartupRefused("--bind takes an IP address (or localhost): %s" % bind)
    if not loop_bind and auth != "trusted-proxy" and not a.i_know_this_is_insecure:
        return StartupRefused(
            "Refusing to bind %s with --auth %s: a non-loopback address is only safe behind an authenticating "
            "proxy (--auth trusted-proxy). Keep the default 127.0.0.1 and expose it with tailscale serve, or "
            "pass --i-know-this-is-insecure if this network is private." % (bind, auth)
        )
    loopback_agent_possible = auth == "tailscale" and loop_bind
    if a.agent_loopback is True and not loopback_agent_possible:
        return StartupRefused(
            "--agent-loopback (AGENT_LOOPBACK=1) works only with --auth tailscale on a loopback --bind "
            "(here: --auth %s, --bind %s). Give agents a token instead: limn token create <instance>" % (auth, bind)
        )
    agent_loopback = loopback_agent_possible and a.agent_loopback is not False
    if a.tailnet_agent and not agent_loopback:
        return StartupRefused(
            "--tailnet-agent (TAILNET_AGENT=1) extends the headerless loopback agent to requests through tailscale serve, "
            "so it needs it on: --auth tailscale, a loopback --bind and no --no-agent-loopback (here: --auth %s, "
            "--bind %s%s). Give agents a token instead: limn token create <instance>"
            % (auth, bind, ", --no-agent-loopback" if a.agent_loopback is False else "")
        )
    try:
        public_hosts = parse_public_hosts(a.public_host)
        trusted_proxies = parse_networks(a.trusted_proxies)
    except ValueError as e:
        return StartupRefused(str(e))
    for opt, v in (
        ("--proxy-user-header", a.proxy_user_header),
        ("--proxy-name-header", a.proxy_name_header),
        ("--proxy-email-header", a.proxy_email_header),
    ):
        if v is not None and not HEADER_NAME_RE.fullmatch(v):
            return StartupRefused("%s takes an HTTP header name: %r" % (opt, v))
    if a.local_user is not None and not valid_login(a.local_user):
        return StartupRefused("--local-user takes a login (no spaces, not 'local' or 'agent:...'): %r" % a.local_user)
    return AccessOptions(
        auth=auth,
        bind=bind,
        agent_loopback=agent_loopback,
        tailnet_agent=bool(a.tailnet_agent),
        public_hosts=public_hosts,
        trusted_proxies=trusted_proxies,
        proxy_user_header=a.proxy_user_header,
        proxy_name_header=a.proxy_name_header,
        proxy_email_header=a.proxy_email_header,
        members_only=bool(a.members_only),
        local_user=a.local_user,
        insecure=bool(a.i_know_this_is_insecure) and not loop_bind and auth != "trusted-proxy",
        agent_token_file=Path(a.agent_token_file).expanduser() if a.agent_token_file else None,
    )


def access_log_lines(
    s: AccessOptions, tokens: int, token_file_present: bool, managed: ManagedAccess, allow: frozenset[str]
) -> list[str]:
    """Startup log lines about access: the provider line, and warnings for a non-loopback bind / the deprecated
    loopback agent. tokens is the number of valid entries in tokens.json; token_file_present whether
    s.agent_token_file exists (only shown when one is configured). managed is the instance access flag now
    (access.json) and allow the --allow logins: a managed instance says so, and says that --allow and --members-only
    are ignored when either was given; an unmanaged one whose --allow holds no valid_login says the list admits nobody."""
    parts: list[str] = [s.auth]
    if s.auth == "local":
        parts.append("owner %s" % local_owner_actor(s.local_user)["login"])
    if s.auth == "trusted-proxy":
        parts.append("proxies %s" % ",".join(str(n) for n in s.trusted_proxies))
        parts.append("user header %s" % s.proxy_user_header)
    parts.append("tokens %d" % tokens)
    if s.agent_token_file is not None:
        parts.append("token file %s (%s)" % (s.agent_token_file, "present" if token_file_present else "absent"))
    parts.append("loopback agent %s" % ("on (deprecated)" if s.agent_loopback else "off"))
    if s.agent_loopback:  # only meaningful where the loopback agent exists
        parts.append("tailnet agent %s" % ("on (deprecated)" if s.tailnet_agent else "off"))
    parts.append("members-only %s" % ("on" if s.members_only else "off"))
    if managed == "managed":
        parts.append("access managed (people.json decides)")
    if managed == "unusable":
        parts.append("access.json unusable (header-identified people refused)")
    if s.public_hosts:
        parts.append("public hosts %s" % ",".join(n + (":%d" % p if p else "") for n, p in s.public_hosts))
    out = ["auth        " + " · ".join(parts)]
    if managed == "managed" and (s.members_only or allow):
        out.append(
            "warning     access.json is managed: %s ignored (people.json decides who is admitted)"
            % " and ".join(n for n, given in (("--allow", bool(allow)), ("--members-only", s.members_only)) if given)
        )
    elif managed == "not-managed" and allow and not any(valid_login(x) for x in allow):
        # allow is the normalised --allow set admission reads, so this judges the same entries. Managed and unusable
        # access.json never consult it. One good entry keeps the list usable, so only an all-rejected list warns.
        out.append(
            "warning     --allow holds no login that can be admitted (rejected: %s) - the list admits nobody"
            % ", ".join(repr(x) for x in sorted(allow))
        )
    if not is_loopback_bind(s.bind):
        out.append(
            "warning     bound to %s (not loopback) - identity provider: %s. Anyone who can reach this port "
            "can try it; only %s"
            % (
                s.bind,
                s.auth,
                "the configured --trusted-proxies may vouch for people"
                if s.auth == "trusted-proxy"
                else "tokens and the provider stand in the way",
            )
        )
    if s.insecure:
        out.append(
            "warning     !!! --i-know-this-is-insecure: --auth %s on %s is NOT an authentication boundary - "
            "anyone on this network can read the manuscript and change pins. Use --auth trusted-proxy behind an "
            "authenticating proxy, or bind 127.0.0.1 and use tailscale serve !!!" % (s.auth, s.bind)
        )
    if s.agent_loopback:
        out.append("warning     " + LOOPBACK_AGENT_DEPRECATION)
    if s.tailnet_agent:
        out.append(
            "warning     --tailnet-agent: a headerless request through tailscale serve (a tagged device) is treated "
            "as the agent - anyone who can reach the tailnet address without an identity can change pins. Give "
            "remote agents a token (limn token create <instance>) and drop TAILNET_AGENT"
        )
    return out


# ---------------------------------------------------------------- the port


def free_port(start: int = 18300, end: int = 18400) -> int | StartupRefused:
    """Find a free port. The point is not to steal someone else's port."""
    for p in range(start, end):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    return StartupRefused("No free port in the %d-%d range. Specify one with --port." % (start, end))


def port_in_use_message(bind: str, port: int) -> str:
    """The one line for a --port another process already listens on."""
    return "limn serve: port %d on %s is already in use - stop the other server, or pick another --port" % (port, bind)


def listen_refusal(bind: str, port: int, e: OSError) -> StartupRefused:
    """The one line for a port that cannot be listened on: taken (EADDRINUSE, a PortTaken), or the OS's reason."""
    if e.errno == errno.EADDRINUSE:
        return PortTaken(port_in_use_message(bind, port))
    return StartupRefused("limn serve: cannot listen on %s port %d: %s" % (bind, port, e.strerror or e))


def probe_port(bind: str, port: int) -> StartupRefused | None:
    """Refuses (one line, exit 1) when --port is taken or is no port number - before a build that can take minutes, and
    instead of the traceback the server constructor would print (observed in the v0.2.0 QA)."""
    fam = socket.AF_INET6 if ":" in bind else socket.AF_INET
    s = socket.socket(fam, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # the same option the server sets (allow_reuse_address)
        s.bind((bind, port))
    except OSError as e:
        return listen_refusal(bind, port, e)
    except OverflowError:
        return StartupRefused("limn serve: --port takes a number from 1 to 65535: %d" % port)
    finally:
        s.close()
    return None


# ---------------------------------------------------------------- names


def name_refusal(what: str, path: Path) -> StartupRefused | None:
    """The refusal of a folder or a document whose path no answer can tell (limn.platform.text.name_fault), or None. what
    says which one it is. Pure."""
    fault = name_fault(str(path))
    if fault is None:
        return None
    return StartupRefused(
        "limn serve: the name of %s %s, so it cannot be told to the viewer and to agents: %s\n"
        "Rename it, and start again." % (what, fault, ascii(str(path)))
    )


# ---------------------------------------------------------------- state folder (§Multiple documents)


NAME_BYTES_MAX = 255  # of one name in a folder, on every file system Limn is likely to meet


def state_slug(src: Path) -> str:
    """Separates state per manuscript - so opening manuscripts A and B at once doesn't mix their pins. A folder whose name
    leaves no room for the mark after it (NAME_BYTES_MAX) gives the beginning of its name."""
    mark = "-" + hashlib.sha1(str(src).encode()).hexdigest()[:8]
    return src.name.encode()[: NAME_BYTES_MAX - len(mark)].decode(errors="ignore") + mark


def data_home(environment: Mapping[str, str]) -> Path:
    """$XDG_DATA_HOME, or ~/.local/share when it is unset or empty, as instances.sh takes it. An empty one taken as a
    path is the current folder, so the pins would be somewhere else at each start."""
    return Path(environment.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def state_dir(state_dir_arg: str | None, src: Path, data_home: Path) -> Path:
    """The state folder: --state-dir (resolved), else <data_home>/limn/serve/<state_slug(src)>. Only decides; the
    caller creates it."""
    return (
        Path(state_dir_arg).expanduser().resolve() if state_dir_arg else data_home / "limn" / "serve" / state_slug(src)
    )


# What flock answers on a file system that has no locks (some network and FUSE mounts).
NO_FILE_LOCKS = frozenset({errno.ENOLCK, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS})


def state_refusal(state: Path, e: OSError) -> StartupRefused:
    """The one line for a state folder that cannot be made, written or locked: its path and the OS's reason. For a file
    system without locks the reason says so and what to do, since the OS's words name neither."""
    reason = str(e.strerror or e)
    if e.errno in NO_FILE_LOCKS:
        reason = "its file system has no file locks (%s); give a --state-dir on a local disk" % reason
    return StartupRefused("limn serve: cannot use the state folder %s: %s" % (state, reason))


@dataclass(frozen=True)
class StateInManuscript:
    """The state folder lies inside the manuscript folder and holds none of the served documents: the run starts, the
    manuscript tree (limn.platform.files.tree_part) and the build copy leave the folder out, and main() prints warning() on
    stderr - the folder holds people.json, tokens.json (hashes), audit.jsonl and events.jsonl, which git or a file
    sync of the manuscript would otherwise carry along."""

    state: Path
    manuscript: Path

    def warning(self) -> str:
        """The one stderr line about it."""
        return (
            "warning: the state folder %s is inside the manuscript %s - Limn leaves it out of the manuscript tree "
            "(snippets, pins, the build copy), but it holds people.json, tokens.json (hashes), audit.jsonl and "
            "events.jsonl: keep it out of git (.gitignore) and file sync, or give a --state-dir outside the manuscript"
            % (self.state, self.manuscript)
        )


def state_placement(state: Path, src: Path, served: Sequence[Path]) -> StateInManuscript | StartupRefused | None:
    """Where the state folder lies against the manuscript folder src, both with symlinks resolved: None outside it
    (the default place, or a folder that holds the manuscript), StateInManuscript inside it, and a refusal when it
    also holds a file of `served` (the documents' main files) - the tree rule never reads a file of the state
    folder, so such a document could take no pin (a state folder that is the manuscript folder itself is one). When
    the system does not say what stands there, a state folder spelled below src is inside it."""
    try:
        held, base = state.resolve(), src.resolve()
    except (OSError, RuntimeError):
        return None
    try:
        inside = state_in_tree(base, held)
        in_state = in_state_folder(base, held)
    except OSError:
        return StateInManuscript(held, base) if held.is_relative_to(base) else None
    if not inside:
        return None
    for f in served:
        with contextlib.suppress(OSError, RuntimeError):
            if in_state(f.resolve()):
                return StartupRefused(
                    "The state folder %s holds %s, a document this run serves: Limn never reads a file of its state "
                    "folder as manuscript, so that document could take no pin. Give a --state-dir outside the "
                    "manuscript (the default) or a folder of its own." % (held, f)
                )
    return StateInManuscript(held, base)


def drop_unfinished_writes(state: Path, folders: Sequence[Path]) -> None:
    """Remove what a killed run was still writing in folders (the state folder and its documents' folders): nothing
    reads those files, they hold logins and pin notes - also of pins deleted for good since - and each kill adds more.

    The caller holds the state folder (.serve.lock) and has started no thread, so the only other writers are
    `limn member` and `limn token`. They write under the people and tokens locks: what was listed before both locks
    are held and is still there after is nobody's. Nothing to remove takes no lock. Says on stderr how many it
    removed; what cannot be listed, locked or removed is a warning there that names it, never a refused start, and keeps
    nothing else from being removed."""
    left: list[Path] = []
    failed: list[tuple[Path, OSError]] = []  # the error of a folder's removal may name only the entry inside it
    for folder in dict.fromkeys(folders):
        try:
            left += unfinished_writes(folder)
        except OSError as error:
            failed.append((folder, error))
    removed = 0
    if left:
        try:
            with store_lock(state, "people"), store_lock(state, "tokens"):
                for path in left:
                    try:
                        if path.is_dir():
                            shutil.rmtree(path)
                        else:
                            path.unlink()
                        removed += 1
                    except FileNotFoundError:
                        pass  # the command that wrote it has put it in place
                    except OSError as error:
                        failed.append((path, error))
        except OSError as error:
            failed.append((state, error))
    if removed:
        print("state: removed %d unfinished write(s) of a killed run from %s" % (removed, state), file=sys.stderr)
    for path, error in failed:
        print("warning: could not remove what a killed run left at %s: %s" % (path, error), file=sys.stderr)


def tighten_state_perms(people_file: Path) -> None:
    """people.json holds logins and roles (roles are permissions). It is written 0600 since v0.2.1; an older file that
    others may write is tightened to 0600 on startup, logged once on stderr. Other state files keep their mode -
    pins.md and pins.jsonl are what agents (possibly another account on the machine) read. A missing file is left
    alone; a chmod that fails is a warning, never a refused start."""
    p = people_file
    try:
        mode = p.stat().st_mode & 0o777
    except OSError:
        return
    if mode & 0o022:
        try:
            os.chmod(p, 0o600)
        except OSError as e:
            print(
                "warning: %s is writable by others (%o) and could not be tightened: %s" % (p, mode, e), file=sys.stderr
            )
            return
        print("people.json: tightened %s from %o to 600 (it was writable by others)" % (p, mode), file=sys.stderr)


# ---------------------------------------------------------------- instance label (§Running multiple manuscript instances at once)


def git_remote_url(src: Path) -> str | None:
    """git origin URL of --manuscript with its credentials removed (redact_remote_url): every reader sees this value in
    /api/meta and pins.md. None if it isn't a git repo or has no origin - a failure never blocks startup."""
    if not shutil.which("git"):
        return None
    try:
        r = run_git(["-C", str(src), "remote", "get-url", "origin"], src, 5)
    except (OSError, subprocess.SubprocessError):
        return None
    url = r.stdout.strip()
    return redact_remote_url(url) if r.returncode == 0 and url else None


# Schemes whose user name is the account to log in as, not a secret: kept so the URL still reads as the agent's own
# `git remote get-url origin`.
SSH_SCHEMES = frozenset({"ssh", "git+ssh", "ssh+git"})


def redact_remote_url(url: str) -> str:
    """url without the credentials a remote may embed (docs/adr/0062). In a URL with a scheme, the user info - everything
    before the last '@' of the authority, which ends at the first '/', '?' or '#' - goes, so a token as the user name
    or the password never reaches a reader; an ssh scheme keeps the user name and drops only a password. A URL with no
    scheme (scp-style user@host:path, a local path) has no user info to remove and is returned unchanged, as is a URL
    whose authority has no '@'."""
    scheme, sep, rest = url.partition("://")
    if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*", scheme):
        return url
    end = min((i for i in map(rest.find, "/?#") if i >= 0), default=len(rest))
    userinfo, at, hostport = rest[:end].rpartition("@")
    if not at:
        return url
    user = userinfo.partition(":")[0] if scheme.lower() in SSH_SCHEMES else ""
    return "%s://%s%s%s" % (scheme, user + "@" if user else "", hostport, rest[end:])


def repo_name_from_url(url: str) -> str:
    """Pulls just the repo name out of the last segment of a git remote URL (strips the .git suffix / trailing slash).

    Also accepts scp-style URLs (user@host:name, path separated by ':' only, no '/') - if a '/' is present,
    split on that; only fall back to ':' when it isn't (so a ':' in the hostname isn't mistaken for the name)."""
    tail = url.rstrip("/")
    tail = tail.rsplit("/", 1)[-1] if "/" in tail else tail.rsplit(":", 1)[-1]
    if tail.endswith(".git"):
        tail = tail[:-4]
    return tail


def default_label(src: Path, repo_url: str | None) -> str:
    """Default label used when --label is absent: the git repo name, or the manuscript folder name if none. What of the
    repo name is not UTF-8 stands as U+FFFD: nobody chose it for a label, so it does not halt the startup."""
    if repo_url:
        name = repo_name_from_url(repo_url)
        if name:
            return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return src.name


def clean_label(v: object) -> str | StartupRefused:
    """Validate a label. Newlines and excessive length are blocked here since they'd break the tool bar / tab title, and
    bytes that are not UTF-8 since no answer can hold them."""
    v = "" if v is None else str(v).strip()
    v = " ".join(v.split())  # collapse newlines/tabs/repeated whitespace to a single space
    if not v:
        v = "원고"
    if len(v) > LABEL_MAX:
        return StartupRefused("--label must be %d characters or fewer: %r" % (LABEL_MAX, v))
    if not is_utf8(v):
        return StartupRefused("--label is not valid UTF-8: %r" % v)
    return v


def run_label(label_arg: str | None, src: Path, repo_url: str | None) -> str | StartupRefused:
    """The label of the run: --label when given (refused when too long, so a typo is never silently truncated), else
    the default label truncated to LABEL_MAX - startup must not halt just because of a long repo name (observed: a
    62-character repo)."""
    return clean_label(label_arg) if label_arg else clean_label(truncate_quote(default_label(src, repo_url), LABEL_MAX))


def pick_accent(label: str) -> str:
    """Pick one from the palette by hashing the label string - the same label always gets the same color."""
    idx = int(hashlib.sha1(label.encode("utf-8")).hexdigest(), 16) % len(ACCENT_PALETTE)
    return ACCENT_PALETTE[idx]


def valid_accent(v: object) -> bool:
    """Whether v is a #rrggbb color."""
    return isinstance(v, str) and ACCENT_RE.fullmatch(v) is not None


def run_accent(accent_arg: str | None, label: str) -> str | StartupRefused:
    """The accent of the run: --accent lowercased (refused unless #rrggbb), else the palette pick for the label."""
    if accent_arg:
        if not valid_accent(accent_arg):
            return StartupRefused("--accent must be in #rrggbb form: %s" % accent_arg)
        return accent_arg.lower()
    return pick_accent(label)


# ---------------------------------------------------------------- the startup summary


# Who reaches a loopback address besides this computer, for each identity mode (--auth). tailscale serve belongs to its own
# mode alone: in front of a run that believes a proxy's headers it would let the tailnet write them.
WAYS_IN: Mapping[AuthProvider, str] = {
    "tailscale": "external exposure only via tailscale serve",
    "trusted-proxy": "reached only through the proxy that signs people in",
    "local": "for this computer only",
}


def summary_lines(c: RunConfig, multi_doc: bool, access_lines: Sequence[str], pdfjs_found: bool) -> list[str]:
    """The startup summary: manuscript (the folder with --doc, else the main .tex), label (ending with the interface
    language, ui-lang=<--ui-lang or browser>), state folder, address, access (access_lines), the allow list, and the
    optional features. pdfjs_found says whether both PDF.js files are in c.pdfjs_dir."""
    bind = c.access.bind
    host = "[%s]" % bind if ":" in bind else bind
    out = [
        "manuscript  %s" % (c.src if multi_doc else c.main),
        "label       %s (%s)%s; ui-lang=%s"
        % (
            c.label,
            c.accent,
            "" if c.repo else " - no git origin, using the folder name as default",
            c.ui_lang or "browser",
        ),
        "state       %s" % c.state,
    ]
    if is_loopback_bind(bind):
        out.append("address     http://%s:%d/   (%s)" % (host, c.port, WAYS_IN[c.access.auth]))
    else:
        out.append("address     http://%s:%d/" % (host, c.port))
    out.extend(access_lines)
    if c.allow:
        out.append(
            "allow       %s%s"
            % (
                ", ".join(sorted(c.allow)),
                " (a loopback request with no header is still allowed)" if c.access.agent_loopback else "",
            )
        )
    if not c.origin_check:
        out.append("warning     --no-origin-check: Host/Origin checking is off (no DNS rebinding defense)")
    if c.git_pull:
        out.append(
            "git-pull    checks main right after startup and every 60 seconds, rebuilding the PDF on a new commit"
        )
    if pdfjs_found:
        out.append("pdf.js      %s (vector rendering)" % c.pdfjs_dir)
    else:
        out.append("warning     pdf.js is missing (%s) - the viewer falls back to PNG" % c.pdfjs_dir)
    return out
