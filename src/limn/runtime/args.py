"""The `limn serve` command line: every option, its default and its help text.

The parser is the CLI's contract (`limn serve --help`, the flags instances.sh passes, the error for a bad value), so it
changes when an option is added or reworded - not when a startup rule changes (those are limn/runtime/startup.py's). What
depends on the server - its one-line description, its version string and the default --float-envs - is passed in by
the composition root (server.build_arg_parser). Building the parser reads two environment variables,
LIMN_AGENT_TOKEN_FILE (the default of --agent-token-file) and LIMN_INSTANCE_URL (the default of --instance-url), and
nothing else.
"""

import argparse
import os
from typing import Literal

from limn.runtime.config import LABEL_MAX, UI_LANGS, UiLang
from limn.security.access import AUTH_PROVIDERS


def positive_integer(raw: str) -> int:
    """Parse a positive whole number (the connection cap, the resolution, the build limit in seconds); anything else is
    an argparse usage error. There is no numeric maximum."""
    try:
        value = int(raw)
    except (ValueError, OverflowError) as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if value <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


class ServeOptions(argparse.Namespace):
    """The options of `limn serve` as its parser fills them in (serve_parser), each with its type and with what holds
    when it is not given."""

    def __init__(self, float_envs: str) -> None:
        """What holds without an argument; the environment is read here, i.e. at startup."""
        super().__init__()
        self.manuscript: str = ""  # required
        self.main: str | None = None
        self.doc: list[str] = []
        self.doc_build: list[str] = []
        self.pair: list[str] = []
        self.port: int | None = None  # None and 0: the server finds a free one
        self.max_connections: int | None = None
        self.state_dir: str | None = None
        self.dpi: int = 150
        self.float_envs: str = float_envs
        self.build_timeout: int = 900
        self.no_build: bool = False
        self.tex: Literal["auto", "host", "docker"] = "auto"
        self.tex_image: str | None = None
        self.allow: str = ""
        self.no_origin_check: bool = False
        self.git_pull: bool = False
        self.pdfjs_dir: str | None = None
        self.label: str | None = None
        self.accent: str | None = None
        self.ui_lang: UiLang | None = None
        self.instance_url: str | None = os.environ.get("LIMN_INSTANCE_URL") or None
        self.ignore_claims: bool = False
        self.auth: str | None = None
        self.agent_loopback: bool | None = None  # neither --agent-loopback nor --no-agent-loopback
        self.tailnet_agent: bool = False
        self.bind: str = "127.0.0.1"
        self.i_know_this_is_insecure: bool = False
        self.public_host: list[str] = []
        self.trusted_proxies: str = "127.0.0.1,::1"
        self.proxy_user_header: str = "X-Forwarded-User"
        self.proxy_name_header: str = "X-Forwarded-Preferred-Username"
        self.proxy_email_header: str | None = None
        self.members_only: bool = False
        self.local_user: str | None = None
        self.agent_token_file: str | None = os.environ.get("LIMN_AGENT_TOKEN_FILE") or None
        self.home: str | None = None


def serve_parser(description: str, version: str, default_envs: str) -> argparse.ArgumentParser:
    """The `limn serve` argument parser: description is the help's first line, version what --version prints,
    default_envs the --float-envs default. Defaults that come from the environment (LIMN_AGENT_TOKEN_FILE,
    LIMN_INSTANCE_URL) are read here, i.e. when the parser is built at startup."""
    ap = argparse.ArgumentParser(prog="limn serve", description=description)
    ap.add_argument("--version", action="version", version=version)
    ap.add_argument("--manuscript", required=True, help="Manuscript source root directory")
    ap.add_argument(
        "--main",
        help="Top-level .tex or .typ filename (auto-detected if omitted). Not used together with --doc; "
        "a Markdown or text document is served with --doc",
    )
    ap.add_argument(
        "--doc",
        action="append",
        metavar="KEY=NAME:PATH",
        help="A document the viewer can switch to (repeatable). PATH is relative to --manuscript. "
        ".tex = LaTeX, .typ = Typst (build root is that folder), .hwp/.hwpx = HWP and .docx = Word (a paragraph stands "
        "for a line; drawn with the tools `limn para setup` prepares), "
        "<build root>::<main.tex> = build root given separately, .pdf = view-only, "
        ".limnmap.json = figure document (the PDF its element map names, imported; ROOT::map sets the map's source "
        "folder), .md = Markdown document (the viewer draws its source; no build), .txt/.py/.json/.bib and other plain "
        "text or source code = text document (shown line for line; no build). The first document is the default. "
        "If omitted, a single document (key main) built from --manuscript/--main",
    )
    ap.add_argument(
        "--doc-build",
        action="append",
        metavar="KEY=PATH",
        help="The build command of figure document KEY (repeatable): an executable file inside the manuscript tree, "
        "PATH relative to --manuscript. Run without a shell or arguments in the document folder, within "
        "--build-timeout, at startup (with --no-build only when nothing is imported yet, the last build failed or it "
        "last ran for another commit), with --git-pull whenever HEAD is a commit it has not run for yet, and on a "
        "rebuild request; its map and PDF are then imported as always",
    )
    ap.add_argument(
        "--pair",
        action="append",
        metavar="SOURCE=TRANSLATION",
        help="Declares two LaTeX documents a translation pair (repeatable): SOURCE and TRANSLATION are the keys of "
        "two --doc documents, both LaTeX documents built from source; a document is in one pair only",
    )
    ap.add_argument("--port", type=int, help="Picks a free port in 18300-18399 if omitted")
    ap.add_argument(
        "--max-connections",
        type=positive_integer,
        metavar="N",
        help="Maximum admitted live connections for this listener (positive integer; omitted: unlimited). "
        "Counts active and idle keep-alive connections; excess sockets close before HTTP parsing",
    )
    ap.add_argument("--state-dir", help="Location of pins and build artifacts")
    ap.add_argument(
        "--dpi",
        type=positive_integer,
        help="Resolution of the PNG pages shown before, or instead of, vector rendering (default 150)",
    )
    ap.add_argument(
        "--float-envs",
        metavar="ENV,...",
        help="LaTeX environments that are the first choice of range for a selection inside them (default %s)"
        % default_envs,
    )
    ap.add_argument(
        "--build-timeout",
        type=positive_integer,
        metavar="SECONDS",
        help="Seconds after which latexmk or a figure document's build command is ended and the build counts as failed "
        "(default 900)",
    )
    ap.add_argument("--no-build", action="store_true", help="Don't rebuild on startup")
    ap.add_argument(
        "--tex",
        choices=("auto", "host", "docker"),
        help="Where latexmk, synctex and Poppler run for a LaTeX document. auto (default): on this machine when latexmk "
        "is on PATH, else in Docker containers when Docker answers. host: always this machine. docker: always "
        "containers; refuses to start without Docker. The first run in Docker makes the TeX image, which takes minutes",
    )
    ap.add_argument(
        "--tex-image",
        metavar="IMAGE",
        help="The Docker image to use instead of Limn's own, pulled when it is not here. It must hold latexmk, synctex, "
        "Perl, Poppler and what the manuscript loads",
    )
    ap.add_argument(
        "--allow",
        help="Allowed logins (comma-separated). Everyone is allowed if empty. The list is not asked about a token or, "
        "while the headerless loopback agent is on (see --no-agent-loopback), a loopback request with no identity "
        "header (curl/agent); a request to *.ts.net with no "
        "identity header (a tag device) is denied (with or without this option, unless --tailnet-agent). Ignored "
        "once the instance's access is managed in the viewer",
    )
    ap.add_argument(
        "--no-origin-check",
        action="store_true",
        help="Turns off Host/Origin checking (DNS rebinding/CSRF defense). Use only when tailscale "
        "serve passes an unexpected Host/Origin and the UI gets a 403",
    )
    ap.add_argument(
        "--git-pull",
        action="store_true",
        help="Checks remote main right after startup and every 60 seconds, rebuilding the PDF on a "
        "new commit. A manual rebuild also does an --ff-only pull of upstream before the copy. Skipped with a screen notice if there are local changes or a divergence",
    )
    ap.add_argument(
        "--pdfjs-dir",
        help="The PDF.js directory the viewer uses for vector rendering (pdf.min.mjs/pdf.worker.min.mjs). "
        "Defaults to the limn/vendor/pdfjs bundled with the package. Falls back to PNG in the viewer if absent",
    )
    ap.add_argument(
        "--label",
        help="A label distinguishing tabs/the tool bar when multiple manuscript viewers are open at once "
        "(%d characters or fewer). Defaults to --manuscript's git origin repo name, or the folder name if not a git repo"
        % LABEL_MAX,
    )
    ap.add_argument(
        "--accent",
        help="The label's accent color (#rrggbb). If omitted, one is picked from a fixed palette by "
        "hashing the label string (the same label always gets the same color)",
    )
    ap.add_argument(
        "--ui-lang",
        choices=UI_LANGS,
        help="The viewer's default interface language for this instance (ko or en). A language a person picks in the "
        "viewer wins; without this option the browser's language decides",
    )
    claims = ap.add_argument_group("document claims (docs/adr/0058-document-claims.md)")
    claims.add_argument(
        "--instance-url",
        metavar="URL",
        help="The URL this instance is reached at, matched against the repository's .limn/claims.json together "
        "with the --public-host names (default $LIMN_INSTANCE_URL, which limn run sets to the instance's tailnet "
        "address). A server with neither cannot be the instance a claim names",
    )
    claims.add_argument(
        "--ignore-claims",
        action="store_true",
        help="Start even when another instance claims a document in the repository's .limn/claims.json (a loud "
        "warning names it). Without it such a start is refused",
    )
    acc = ap.add_argument_group("access control (docs/adr/0002-access-control.md)")
    acc.add_argument(
        "--auth",
        choices=AUTH_PROVIDERS,
        help="Identity provider. tailscale (default): Tailscale-User-* headers from a loopback peer "
        "(tailscale serve). local: a single user on this machine - every loopback request is the "
        "owner; agents use a token. trusted-proxy: identity headers set by an authenticating reverse "
        "proxy, trusted only from --trusted-proxies. Every provider accepts 'Authorization: Bearer "
        "<token>' (limn token create)",
    )
    lb = acc.add_mutually_exclusive_group()
    lb.add_argument(
        "--no-agent-loopback",
        dest="agent_loopback",
        action="store_const",
        const=False,
        help="Refuse (401) loopback requests with no identity header or token instead of treating them "
        "as the agent (the deprecated v0.1 behaviour, on by default under --auth tailscale)",
    )
    lb.add_argument(
        "--agent-loopback",
        dest="agent_loopback",
        action="store_const",
        const=True,
        help="Explicitly keep the deprecated headerless loopback agent. Refuses to start where it cannot "
        "apply (--auth local or trusted-proxy, or a non-loopback --bind)",
    )
    acc.add_argument(
        "--tailnet-agent",
        action="store_true",
        help="Also treat a headerless request that arrives through tailscale serve (Host *.ts.net or a "
        "--public-host, e.g. from a tagged device) as the agent, as v0.2.0 did. Off by default: such "
        "requests get 403 and remote agents use a token. Needs the loopback agent (deprecated)",
    )
    acc.add_argument(
        "--bind",
        help="Listen address (default 127.0.0.1). A non-loopback address needs --auth trusted-proxy or "
        "--i-know-this-is-insecure",
    )
    acc.add_argument(
        "--i-know-this-is-insecure",
        action="store_true",
        help="Allow a non-loopback --bind without --auth trusted-proxy (prints a loud warning)",
    )
    acc.add_argument(
        "--public-host",
        action="append",
        metavar="NAME[:PORT]",
        help="A public host name the server is reached under (repeatable or comma-separated): accepted as "
        "Host and as https Origin (port 443 unless given), and used as the pins.md base URL",
    )
    acc.add_argument(
        "--trusted-proxies",
        metavar="IP/CIDR,...",
        help="Peers whose identity headers --auth trusted-proxy trusts (default 127.0.0.1,::1)",
    )
    acc.add_argument(
        "--proxy-user-header",
        help="Header carrying the user under --auth trusted-proxy (default X-Forwarded-User)",
    )
    acc.add_argument(
        "--proxy-name-header",
        help="Header carrying the display name (default X-Forwarded-Preferred-Username)",
    )
    acc.add_argument(
        "--proxy-email-header", help="Optional header carrying the e-mail; when present it is used as the login"
    )
    acc.add_argument(
        "--members-only",
        action="store_true",
        help="Admit only people listed in people.json (limn member add) or --allow; others get 403 and are not recorded",
    )
    acc.add_argument("--local-user", help="The owner's login under --auth local (default $USER, then 'owner')")
    acc.add_argument(
        "--agent-token-file",
        metavar="PATH",
        help="Where agents on this machine keep this instance's token (limn token create <instance> "
        "--save; default $LIMN_AGENT_TOKEN_FILE, which limn run sets). Never read: once the file "
        "exists, pins.md and the 401 for a headerless local request tell agents to send it",
    )
    ap.add_argument(
        "--home",
        metavar="LAUNCH_FILE",
        help="Used by `limn home`, which starts one such server for each of its papers: the socket, the people and the "
        "base path are the launch file's, builds run in containers only, and the server ends with the home. Not "
        "combined with options about the port, access or a build on this machine",
    )
    ap.set_defaults(**vars(ServeOptions(default_envs)))
    return ap
