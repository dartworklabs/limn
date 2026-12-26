"""The serve startup rules, arguments, and config, driven directly with plain values.

The composition (server.start: configure_access, the --port probe, configure_run, prepare, report, listen) runs in
src/limn/security/tests/test_access.py (StartupRules, TailnetAgentStartup) and as a real process in src/limn/security/tests/test_access.py (ServeBusyPort)
and src/limn/administration/tests/test_token_file.py. This file pins each rule, every access refusal's exact message (a security
boundary, docs/adr/0002-access-control.md) and the module boundary. DocArgs hands make_docs a frozen RunPaths of its
own, as server.configure_run does once the state folder is known.

Run: uv run pytest -q src/limn/runtime/tests/test_startup.py
"""

import argparse
import ast
import dataclasses
import errno
import inspect
import io
import ipaddress
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import typing
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given, strategies as st

from limn.administration import serve_documents as startup_documents
from limn.administration.document_claims_service import CLAIMS_REFUSED_STATUS
from limn.administration.serve_documents import (
    DocDotNamed,
    DocExtendedMalformed,
    DocExtendedWrongKind,
    DocFileMissing,
    DocKeyInvalid,
    DocKeyRepeated,
    DocKindUnknown,
    DocMainAbsolute,
    DocMainOutsideRoot,
    DocNameEmpty,
    DocNameNotText,
    DocNameTooLong,
    DocNameUnseparated,
    DocNotKeyed,
    DocOutsideManuscript,
    DocPathEmpty,
    DocRootMissing,
    RunDocuments,
    TooManyDocs,
)
from limn.platform import files
from limn.runtime import args, config, startup
from limn.runtime.documents import DOCS_MAX, TEXT_SUFFIXES, RunPaths
from limn.runtime.startup import AccessOptions, StartupRefused
from limn.security.access import LOOPBACK_AGENT_DEPRECATION

from helpers import DEFAULT_ACCESS, MINI_PDF, TEX as FIXTURE_TEX, ps, run_config
from helpers_folder_names import another_name
from helpers_odd_names import LINE_ENDS, is_text, odd_names

SRC = Path(__file__).resolve().parents[4] / "src" / "limn"
TEX = "\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n"


def parse(*argv: str) -> argparse.Namespace:
    """A `limn serve` command line with --manuscript x and argv, parsed by the real parser."""
    return args.serve_parser("Limn test", "limn 0", "figure").parse_args(["--manuscript", "x", *argv])


def options(*argv: str) -> AccessOptions:
    """The access options of a command line the rules accept; a refusal fails the test."""
    got = startup.access_options(parse(*argv))
    assert isinstance(got, AccessOptions), got
    return got


def refusal(*argv: str) -> str:
    """The message of a command line the access rules refuse."""
    got = startup.access_options(parse(*argv))
    assert isinstance(got, StartupRefused), got
    return got.message


class ModuleBoundary(unittest.TestCase):
    """The startup modules decide and describe; the composition root (server.py) applies and exits."""

    def test_no_server_import_no_run_settings_global_no_exit(self):
        """Neither imports limn.server, names the global C, or calls sys.exit (R3: only server.serve exits)."""
        for name in ("runtime/startup.py", "runtime/args.py", "runtime/config.py", "administration/serve_documents.py"):
            tree = ast.parse((SRC / name).read_text(encoding="utf-8"))
            with self.subTest(name):
                modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
                modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
                self.assertFalse({m for m in modules if m.startswith(("limn.server", "server"))}, modules)
                names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
                self.assertNotIn("C", names)
                exits = [
                    c
                    for c in ast.walk(tree)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "exit"
                ]
                self.assertEqual(exits, [])

    def test_access_options_are_run_settings_of_the_same_name(self):
        """The access options are one field of the run settings (RunConfig.access, what start() binds), and a command
        line with no access flags starts with exactly the v0.1-equivalent defaults (helpers.DEFAULT_ACCESS)."""
        fields = [f.name for f in dataclasses.fields(AccessOptions)]
        self.assertIs(config.AccessOptions, AccessOptions)
        self.assertIs({f.name: f.type for f in dataclasses.fields(config.RunConfig)}["access"], AccessOptions)
        defaults = options()
        for name in fields:
            with self.subTest(name):
                self.assertEqual(getattr(defaults, name), getattr(DEFAULT_ACCESS, name))


class AccessRefusals(unittest.TestCase):
    """Every refused access combination, with the exact message main() prints before exiting with status 1."""

    def test_bind_must_be_an_address(self):
        """A --bind that is not an IP address or localhost."""
        for bad in ("notanip", "example.com"):
            self.assertEqual(refusal("--bind", bad), "--bind takes an IP address (or localhost): %s" % bad)

    def test_non_loopback_bind_needs_trusted_proxy_or_the_insecure_flag(self):
        """Loopback only by default: tailscale and local refuse any non-loopback address, IPv4 or IPv6."""
        for auth, bind in (("tailscale", "0.0.0.0"), ("local", "0.0.0.0"), ("tailscale", "::"), ("local", "10.1.2.3")):
            with self.subTest(auth=auth, bind=bind):
                self.assertEqual(
                    refusal("--auth", auth, "--bind", bind),
                    "Refusing to bind %s with --auth %s: a non-loopback address is only safe behind an "
                    "authenticating proxy (--auth trusted-proxy). Keep the default 127.0.0.1 and expose it "
                    "with tailscale serve, or pass --i-know-this-is-insecure if this network is private."
                    % (bind, auth),
                )

    def test_explicit_loopback_agent_only_under_tailscale_on_loopback(self):
        """--agent-loopback where the headerless agent cannot exist refuses to start."""
        for argv, auth, bind in (
            (("--auth", "local"), "local", "127.0.0.1"),
            (("--auth", "trusted-proxy"), "trusted-proxy", "127.0.0.1"),
            (("--auth", "trusted-proxy", "--bind", "0.0.0.0"), "trusted-proxy", "0.0.0.0"),
            (("--bind", "0.0.0.0", "--i-know-this-is-insecure"), "tailscale", "0.0.0.0"),
        ):
            with self.subTest(argv):
                self.assertEqual(
                    refusal(*argv, "--agent-loopback"),
                    "--agent-loopback (AGENT_LOOPBACK=1) works only with --auth tailscale on a loopback "
                    "--bind (here: --auth %s, --bind %s). Give agents a token instead: limn token create "
                    "<instance>" % (auth, bind),
                )

    def test_tailnet_agent_needs_the_loopback_agent(self):
        """--tailnet-agent without the loopback agent; --no-agent-loopback is named when it was the cause."""
        for argv, auth, bind, extra in (
            (("--no-agent-loopback",), "tailscale", "127.0.0.1", ", --no-agent-loopback"),
            (("--auth", "local"), "local", "127.0.0.1", ""),
            (("--auth", "trusted-proxy"), "trusted-proxy", "127.0.0.1", ""),
            (("--bind", "0.0.0.0", "--i-know-this-is-insecure"), "tailscale", "0.0.0.0", ""),
        ):
            with self.subTest(argv):
                self.assertEqual(
                    refusal(*argv, "--tailnet-agent"),
                    "--tailnet-agent (TAILNET_AGENT=1) extends the headerless loopback agent to requests "
                    "through tailscale serve, so it needs it on: --auth tailscale, a loopback --bind and no "
                    "--no-agent-loopback (here: --auth %s, --bind %s%s). Give agents a token instead: limn "
                    "token create <instance>" % (auth, bind, extra),
                )

    def test_bad_hosts_networks_headers_and_local_user(self):
        """The value checks, each with its own message."""
        cases = [
            (
                ("--public-host", "https://x.example.com/"),
                "--public-host takes a DNS name with an optional :port, got 'https://x.example.com/'",
            ),
            (("--public-host", "localhost"), "--public-host takes a DNS name with an optional :port, got 'localhost'"),
            (
                ("--trusted-proxies", "proxy.example.com"),
                "--trusted-proxies takes IP addresses or CIDR ranges, got 'proxy.example.com'",
            ),
            (("--trusted-proxies", " , "), "--trusted-proxies is empty"),
            (("--proxy-user-header", "X User"), "--proxy-user-header takes an HTTP header name: 'X User'"),
            (("--proxy-name-header", "X_Name"), "--proxy-name-header takes an HTTP header name: 'X_Name'"),
            (("--proxy-email-header=X Email",), "--proxy-email-header takes an HTTP header name: 'X Email'"),
        ]
        for login in ("agent:me", "local", "a b", ""):
            cases.append(
                (
                    ("--local-user", login),
                    "--local-user takes a login (no spaces, not 'local' or 'agent:...'): %r" % login,
                )
            )
        for argv, message in cases:
            with self.subTest(argv):
                self.assertEqual(refusal(*argv), message)

    def test_an_auth_name_outside_the_providers_is_refused_first(self):
        """argparse's choices keep --auth to the providers; a namespace built another way is still parsed here, before
        any other rule, so no unknown provider reaches the run settings."""
        a = argparse.Namespace(**dict(vars(parse("--bind", "0.0.0.0")), auth="Tailscale"))
        self.assertEqual(
            startup.access_options(a),
            StartupRefused("--auth takes one of tailscale, local, trusted-proxy: 'Tailscale'"),
        )

    def test_the_first_fault_in_rule_order_is_the_one_reported(self):
        """bind, then the loopback agent, then hosts/networks, then headers, then --local-user."""
        self.assertTrue(refusal("--bind", "0.0.0.0", "--local-user", "agent:x").startswith("Refusing to bind"))
        self.assertTrue(
            refusal("--auth", "local", "--agent-loopback", "--tailnet-agent").startswith("--agent-loopback")
        )
        self.assertTrue(refusal("--public-host", "x/", "--trusted-proxies", "bad").startswith("--public-host"))
        self.assertTrue(
            refusal("--proxy-user-header", "a b", "--local-user", "agent:x").startswith("--proxy-user-header")
        )


class AccessAccepted(unittest.TestCase):
    """What an accepted command line starts with."""

    def test_loopback_agent_only_under_tailscale_on_loopback(self):
        """On by default under tailscale on any loopback bind; forced off elsewhere, off with --no-agent-loopback."""
        for bind in ("127.0.0.1", "127.0.0.2", "::1", "localhost"):
            self.assertTrue(options("--bind", bind).agent_loopback, bind)
        self.assertFalse(options("--no-agent-loopback").agent_loopback)
        self.assertFalse(options("--auth", "local").agent_loopback)
        self.assertFalse(options("--auth", "trusted-proxy", "--bind", "0.0.0.0").agent_loopback)
        self.assertFalse(options("--bind", "0.0.0.0", "--i-know-this-is-insecure").agent_loopback)
        self.assertTrue(options("--tailnet-agent").tailnet_agent)

    def test_insecure_only_marks_a_non_loopback_bind_without_trusted_proxy(self):
        """The loud warning's flag: set only where the insecure flag actually opened a non-loopback bind."""
        self.assertTrue(options("--bind", "0.0.0.0", "--i-know-this-is-insecure").insecure)
        self.assertFalse(options("--i-know-this-is-insecure").insecure)
        self.assertFalse(options("--auth", "trusted-proxy", "--bind", "0.0.0.0", "--i-know-this-is-insecure").insecure)

    def test_values_are_parsed(self):
        """Hosts, networks, headers, members-only, local user and the token file path (with ~ expanded)."""
        got = options(
            "--auth",
            "trusted-proxy",
            "--public-host",
            "A.example.com:8443,b.example.com",
            "--trusted-proxies",
            "10.0.0.0/8",
            "--proxy-email-header",
            "X-Email",
            "--members-only",
            "--local-user",
            "alice",
            "--agent-token-file",
            "~/t.token",
        )
        self.assertEqual(got.public_hosts, (("a.example.com", 8443), ("b.example.com", None)))
        self.assertEqual(got.trusted_proxies, (ipaddress.ip_network("10.0.0.0/8"),))
        self.assertEqual((got.proxy_email_header, got.members_only, got.local_user), ("X-Email", True, "alice"))
        self.assertEqual(got.agent_token_file, Path("~/t.token").expanduser())


class AccessLog(unittest.TestCase):
    """access_log_lines(): the startup lines about access."""

    def test_default_line_and_deprecation_warning(self):
        """The v0.1-equivalent start: the provider line and the loopback-agent warning."""
        self.assertEqual(
            startup.access_log_lines(options(), 0, False, "not-managed", frozenset()),
            [
                "auth        tailscale · tokens 0 · loopback agent on (deprecated) · tailnet agent off · members-only off",
                "warning     " + LOOPBACK_AGENT_DEPRECATION,
            ],
        )

    def test_trusted_proxy_on_a_public_address(self):
        """Proxies, header, token count and file, public hosts, and the not-loopback warning."""
        got = options(
            "--auth",
            "trusted-proxy",
            "--bind",
            "0.0.0.0",
            "--trusted-proxies",
            "10.0.0.0/8",
            "--public-host",
            "a.example.com:8443",
            "--agent-token-file",
            "/x/t.token",
            "--members-only",
        )
        self.assertEqual(
            startup.access_log_lines(got, 2, True, "not-managed", frozenset()),
            [
                "auth        trusted-proxy · proxies 10.0.0.0/8 · user header X-Forwarded-User · tokens 2 · token file "
                "/x/t.token (present) · loopback agent off · members-only on · public hosts a.example.com:8443",
                "warning     bound to 0.0.0.0 (not loopback) - identity provider: trusted-proxy. Anyone who can reach this "
                "port can try it; only the configured --trusted-proxies may vouch for people",
            ],
        )

    def test_managed_line_says_the_arguments_are_ignored(self):
        """A managed instance says so, and warns that --allow and --members-only no longer decide; unmanaged adds nothing."""
        lines = startup.access_log_lines(options("--members-only"), 0, False, "managed", frozenset({"a@example.com"}))
        self.assertIn("members-only on · access managed (people.json decides)", lines[0])
        self.assertEqual(
            lines[1],
            "warning     access.json is managed: --allow and --members-only ignored (people.json decides who is admitted)",
        )
        self.assertEqual(len(startup.access_log_lines(options(), 0, False, "managed", frozenset())), 2)  # no warning
        self.assertIn("access.json unusable", startup.access_log_lines(options(), 0, False, "unusable", frozenset())[0])

    def test_allow_list_with_no_admissible_login_warns_and_names_the_entries(self):
        """An --allow whose every entry valid_login refuses admits nobody: one warning line names them, sorted."""
        # "a@example.com b@example.com" is the space-separated typo (one entry); "local" and "agent:x" are reserved.
        allow = frozenset({"a@example.com b@example.com", "local", "agent:x"})
        lines = startup.access_log_lines(options(), 0, False, "not-managed", allow)
        self.assertIn(
            "warning     --allow holds no login that can be admitted (rejected: "
            "'a@example.com b@example.com', 'agent:x', 'local') - the list admits nobody",
            lines,
        )
        self.assertEqual(sum("--allow holds no login" in line for line in lines), 1)

    def test_allow_list_with_one_admissible_login_or_none_at_all_is_quiet(self):
        """One good entry among bad ones is a partly usable list, and an empty list is the open default: no warning."""
        for allow in (frozenset({"a@example.com", "local"}), frozenset({"alice@exmaple", "com"}), frozenset()):
            lines = startup.access_log_lines(options(), 0, False, "not-managed", allow)
            self.assertFalse(any("--allow holds no login" in line for line in lines), allow)

    def test_managed_or_unusable_access_does_not_warn_about_an_ignored_allow_list(self):
        """access.json decides there, not --allow: the managed 'ignored' warning is the only one, and unusable adds none."""
        allow = frozenset({"local"})
        for managed in ("managed", "unusable"):
            lines = startup.access_log_lines(options(), 0, False, managed, allow)
            self.assertFalse(any("--allow holds no login" in line for line in lines), managed)

    def test_insecure_and_tailnet_warnings(self):
        """The loud insecure warning, the local owner, and the tailnet-agent warning."""
        lines = startup.access_log_lines(
            options("--auth", "local", "--local-user", "bob", "--bind", "0.0.0.0", "--i-know-this-is-insecure"),
            0,
            False,
            "not-managed",
            frozenset(),
        )
        self.assertEqual(lines[0], "auth        local · owner bob · tokens 0 · loopback agent off · members-only off")
        self.assertTrue(
            lines[2].startswith("warning     !!! --i-know-this-is-insecure: --auth local on 0.0.0.0 is NOT")
        )
        lines = startup.access_log_lines(options("--tailnet-agent"), 0, False, "not-managed", frozenset())
        self.assertIn("tailnet agent on (deprecated)", lines[0])
        self.assertTrue(lines[-1].startswith("warning     --tailnet-agent: a headerless request"))


class Port(unittest.TestCase):
    """The --port probe and the one line for a port that cannot be listened on."""

    def test_listen_refusal_names_a_taken_port_or_the_os_reason(self):
        """EADDRINUSE is the 'already in use' line; any other error quotes the OS's reason."""
        self.assertEqual(
            startup.listen_refusal("127.0.0.1", 18999, OSError(errno.EADDRINUSE, "in use")),
            StartupRefused(
                "limn serve: port 18999 on 127.0.0.1 is already in use - stop the other server, or pick another --port"
            ),
        )
        self.assertEqual(
            startup.listen_refusal("10.0.0.9", 80, OSError(errno.EADDRNOTAVAIL, "Cannot assign")),
            StartupRefused("limn serve: cannot listen on 10.0.0.9 port 80: Cannot assign"),
        )

    def test_probe_refuses_a_taken_port_and_passes_a_free_one(self):
        """A port another socket listens on refuses; the same port once closed passes."""
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            port = s.getsockname()[1]
            self.assertEqual(
                startup.probe_port("127.0.0.1", port), StartupRefused(startup.port_in_use_message("127.0.0.1", port))
            )
        self.assertIsNone(startup.probe_port("127.0.0.1", port))

    def test_probe_refuses_a_number_that_is_no_port(self):
        """A --port outside 1-65535 is one line naming the number, not the socket module's OverflowError."""
        for port in (-5, 65536, 70000):
            with self.subTest(port=port):
                self.assertEqual(
                    startup.probe_port("127.0.0.1", port),
                    StartupRefused("limn serve: --port takes a number from 1 to 65535: %d" % port),
                )

    def test_no_free_port_is_a_refusal(self):
        """Every port of the range answers: the refusal names the range."""
        with mock.patch.object(startup.socket, "socket") as sock:
            sock.return_value.__enter__.return_value.connect_ex.return_value = 0
            self.assertEqual(
                startup.free_port(18300, 18302),
                StartupRefused("No free port in the 18300-18302 range. Specify one with --port."),
            )


class Documents(unittest.TestCase):
    """pick_documents() and state_dir(): what a command line serves and where its state lives."""

    def setUp(self):
        """A manuscript with main.tex, sub/r.tex and a view-only PDF."""
        self.tmp = tempfile.TemporaryDirectory()
        self.ms = Path(self.tmp.name).resolve() / "ms"
        (self.ms / "sub").mkdir(parents=True)
        (self.ms / "main.tex").write_text(TEX, encoding="utf-8")
        (self.ms / "sub" / "r.tex").write_text(TEX, encoding="utf-8")
        (self.ms / "view.pdf").write_bytes(b"%PDF-1.4\n")

    def tearDown(self):
        """Remove the manuscript."""
        self.tmp.cleanup()

    def test_refusals_in_order(self):
        """A missing folder first, then --doc with --main, a bad --doc, a missing --main."""
        missing = self.ms / "nope"
        self.assertEqual(
            startup_documents.pick_documents(missing, ["x=y:main.tex"], "main.tex"),
            StartupRefused("Manuscript directory does not exist: %s" % missing),
        )
        self.assertEqual(
            startup_documents.pick_documents(self.ms, ["x=y:bad.tex"], "main.tex"),
            StartupRefused("--doc and --main are not used together - the main file is set via the --doc path."),
        )
        self.assertEqual(
            startup_documents.pick_documents(self.ms, ["x=y:none.tex"], None),
            StartupRefused("--doc x: the file does not exist: %s" % (self.ms / "none.tex")),
        )
        self.assertEqual(
            startup_documents.pick_documents(self.ms, [], "none.tex"),
            StartupRefused("The main file does not exist: %s" % (self.ms / "none.tex")),
        )

    def test_main_is_the_first_latex_document_or_the_detected_one(self):
        """Under --doc the run's main is the first LaTeX document's (a PDF listed first is skipped); without --doc it
        is --main or the single top-level .tex, and there are no --doc documents."""
        got = startup_documents.pick_documents(self.ms, ["rv=View:view.pdf", "rr=R:sub/r.tex"], None)
        assert isinstance(got, RunDocuments)
        self.assertEqual(([d["key"] for d in got.docs or []], got.main), (["rv", "rr"], self.ms / "sub" / "r.tex"))
        only_pdf = startup_documents.pick_documents(self.ms, ["rv=View:view.pdf"], None)
        assert isinstance(only_pdf, RunDocuments)
        self.assertEqual(only_pdf.main, self.ms / "view.pdf")
        self.assertEqual(startup_documents.pick_documents(self.ms, [], None), RunDocuments(None, self.ms / "main.tex"))
        self.assertEqual(
            startup_documents.pick_documents(self.ms, [], "main.tex"), RunDocuments(None, self.ms / "main.tex")
        )

    def test_an_empty_data_home_is_the_usual_one(self):
        """`XDG_DATA_HOME= limn serve` kept its pins below the folder it was started in."""
        usual = Path.home() / ".local/share"
        self.assertEqual([startup.data_home(env) for env in ({}, {"XDG_DATA_HOME": ""})], [usual, usual])
        self.assertEqual(startup.data_home({"XDG_DATA_HOME": "/d"}), Path("/d"))

    def test_state_dir(self):
        """--state-dir resolved, else the per-manuscript slug under the data home."""
        self.assertEqual(startup.state_dir(str(self.ms / "st" / ".." / "st2"), self.ms, Path("/d")), self.ms / "st2")
        self.assertEqual(
            startup.state_dir(None, self.ms, Path("/d")), Path("/d") / "limn" / "serve" / startup.state_slug(self.ms)
        )
        self.assertTrue(startup.state_slug(self.ms).startswith("ms-"))

    def test_the_state_folder_of_any_manuscript_can_be_made(self):
        """A folder with a name of 255 bytes, the longest there is, left no room for the mark after it, and the run ended in
        a traceback. A name that leaves room is whole, as every folder made before has it."""
        for name in (*filter(is_text, odd_names()), "a" * 255, "가" * 85, "a" + "가" * 84):
            with self.subTest(name=name):
                slug = startup.state_slug(Path("/m") / name)
                self.assertLessEqual(len(slug.encode()), 255)
                self.assertRegex(slug, "-[0-9a-f]{8}\\Z")
                kept = slug[:-9]
                self.assertTrue(kept == name or name.startswith(kept) and len(name.encode()) > 246, slug)
                (self.ms / slug).mkdir()

    def test_a_name_no_answer_can_tell_is_refused_and_any_other_is_not(self):
        """The refusal is one line that names the document, the reason and the name, all of it printable; the name is
        refused just when a JSON answer or a line of pins.md would lose it."""
        for name in odd_names():
            with self.subTest(name=ascii(name)):
                got = startup.name_refusal("document m", Path("/m") / (name + ".tex"))
                ended = [end for end in LINE_ENDS if end in name]
                if is_text(name) and not ended:
                    self.assertIsNone(got)
                    continue
                self.assertTrue(got.message.startswith("limn serve: the name of document m "), got.message)
                self.assertEqual(got.message.count("\n"), 1)
                self.assertTrue(got.message.isascii())
                self.assertIn("line break" if is_text(name) else "not valid UTF-8", got.message)

    def test_a_run_is_refused_for_such_a_name_before_it_makes_a_state_folder(self):
        """A Latin-1 name of one document ended the whole run in a traceback; a line break in one gave agents another
        name. The manuscript folder's own name is judged too."""
        folder = self.ms / "one\u2028two"
        folder.mkdir()
        (folder / "main.tex").write_text(TEX, encoding="utf-8")
        got = startup_documents.pick_documents(folder, [], None)
        self.assertRegex(got.message, "the manuscript folder holds a line break .U.2028.")
        for name, why in ((os.fsdecode(b"r\xe9sum\xe9.md"), "not valid UTF-8"), ("a\nb.md", "line break")):
            try:
                (self.ms / name).write_text("x\n", encoding="utf-8")
            except OSError:
                self.skipTest("this disk takes no such name")
            got = startup_documents.pick_documents(self.ms, ["ok=Ok:main.tex", "m=Notes:" + name], None)
            self.assertRegex(got.message, "the name of document m .*" + why)

    def test_a_latex_main_no_build_can_end_with_is_refused_by_name(self):
        """latexmk cannot take a backtick, and TeX leaves no SyncTeX beside a main file whose name is too long, which the
        build's log put down to a switch. The longest name TeX takes is served, and so is a text document of any."""
        for stem, why in (
            ("a`b", "holds a backtick"),
            ("a" * 242, "is 242 bytes long without its suffix"),
            ("가" * 81, "is 243 bytes long without its suffix"),
            ("a" * 241, None),
        ):
            with self.subTest(stem=stem[:4]):
                for suffix in (".tex", ".txt"):
                    (self.ms / (stem + suffix)).write_text(TEX, encoding="utf-8")
                got = startup_documents.pick_documents(self.ms, [], stem + ".tex")
                if why is None:
                    self.assertEqual(got, RunDocuments(None, self.ms / (stem + ".tex")))
                else:
                    self.assertRegex(got.message, "the main file of document main " + why)
                text = startup_documents.pick_documents(self.ms, ["t=T:%s.txt" % stem], None)
                self.assertIsInstance(text, RunDocuments)

    def test_tighten_only_group_or_world_writable_people_json(self):
        """0666 becomes 0600; 0644 and a missing file are left alone."""
        p = self.ms / "people.json"
        startup.tighten_state_perms(p)  # missing: nothing happens
        p.write_text("{}", encoding="utf-8")
        os.chmod(p, 0o644)
        startup.tighten_state_perms(p)
        self.assertEqual(p.stat().st_mode & 0o777, 0o644)
        os.chmod(p, 0o666)
        with mock.patch.object(startup.sys, "stderr"):
            startup.tighten_state_perms(p)
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)


class StatePlacement(unittest.TestCase):
    """state_placement(): a state folder inside the manuscript starts with a warning, one that holds a served document
    is refused, and one elsewhere is none of its business."""

    def setUp(self):
        """A manuscript with main.tex and sub/r.tex, and a folder beside it."""
        self.tmp = tempfile.TemporaryDirectory()
        self.ms = Path(self.tmp.name).resolve() / "ms"
        (self.ms / "sub").mkdir(parents=True)
        (self.ms / "main.tex").write_text(TEX, encoding="utf-8")
        (self.ms / "sub" / "r.tex").write_text(TEX, encoding="utf-8")
        self.served = [self.ms / "main.tex"]

    def tearDown(self):
        """Remove the manuscript."""
        self.tmp.cleanup()

    def test_outside_the_manuscript_is_fine(self):
        """The default place, a folder beside the manuscript and a folder that holds it are all None."""
        for state in (
            Path(self.tmp.name) / "data" / "limn" / "serve" / "ms-1",
            Path(self.tmp.name) / "st",
            self.ms.parent,
        ):
            self.assertIsNone(startup.state_placement(state, self.ms, self.served), state)

    def test_inside_the_manuscript_warns_and_names_both_folders(self):
        """<ms>/limn-state (not yet created) and <ms>/.limn are StateInManuscript; the warning names the state folder,
        the manuscript, what the folder holds and what to do."""
        for rel in ("limn-state", ".limn", "sub/state"):
            got = startup.state_placement(self.ms / rel, self.ms, self.served)
            self.assertEqual(got, startup.StateInManuscript(self.ms / rel, self.ms), rel)
        line = startup.StateInManuscript(self.ms / "limn-state", self.ms).warning()
        self.assertTrue(
            line.startswith(
                "warning: the state folder %s is inside the manuscript %s" % (self.ms / "limn-state", self.ms)
            )
        )
        for word in ("people.json", "tokens.json", ".gitignore", "--state-dir"):
            self.assertIn(word, line)

    def test_a_folder_given_under_another_name_is_placed_where_it_stands(self):
        """--state-dir below another name of the manuscript folder is inside it, not yet created or not; one that holds
        a served document under another name is refused."""
        with another_name(self.ms, "MS") as other:
            for state in (other / "limn-state", other / "sub"):
                got = startup.state_placement(state, self.ms, self.served)
                self.assertEqual(got, startup.StateInManuscript(state, self.ms))
            got = startup.state_placement(other / "sub", self.ms, [self.ms / "sub" / "r.tex"])
            self.assertIsInstance(got, StartupRefused)

    def test_a_folder_the_system_does_not_answer_for_is_placed_by_its_name(self):
        """The system refuses to say which folder stands there: below the manuscript by name still warns."""
        with mock.patch.object(files, "_standing_at", side_effect=PermissionError(13, "denied")):
            got = startup.state_placement(self.ms / "limn-state", self.ms, self.served)
            self.assertEqual(got, startup.StateInManuscript(self.ms / "limn-state", self.ms))
            self.assertIsNone(startup.state_placement(self.ms.with_name("st"), self.ms, self.served))

    def test_a_state_folder_holding_a_served_document_is_refused(self):
        """The manuscript folder itself, or a sub-folder holding a --doc's main file, would leave that document no
        file a pin may name - refused with a message naming both; a sub-folder of a document that is not served warns."""
        self.assertEqual(
            startup.state_placement(self.ms, self.ms, self.served),
            StartupRefused(
                "The state folder %s holds %s, a document this run serves: Limn never reads a file of its state folder "
                "as manuscript, so that document could take no pin. Give a --state-dir outside the manuscript (the "
                "default) or a folder of its own." % (self.ms, self.ms / "main.tex")
            ),
        )
        got = startup.state_placement(self.ms / "sub", self.ms, [self.ms / "main.tex", self.ms / "sub" / "r.tex"])
        self.assertIsInstance(got, StartupRefused)
        self.assertIn(str(self.ms / "sub" / "r.tex"), got.message)
        self.assertIsInstance(startup.state_placement(self.ms / "sub", self.ms, self.served), startup.StateInManuscript)


class LabelAndAccent(unittest.TestCase):
    """run_label() and run_accent(): the instance's label and accent."""

    def test_explicit_label_is_refused_when_long_the_default_is_truncated(self):
        """A typo in --label is never silently truncated; a long repo name never halts startup."""
        self.assertIsInstance(startup.run_label("x" * (startup.LABEL_MAX + 1), Path("/m"), None), StartupRefused)
        long_repo = "git@example.com:org/" + "r" * 60 + ".git"
        label = startup.run_label(None, Path("/m"), long_repo)
        self.assertIsInstance(label, str)
        self.assertLessEqual(len(label), startup.LABEL_MAX)
        self.assertEqual(startup.run_label(None, Path("/m/paper"), None), "paper")
        self.assertEqual(startup.run_label(" A\nB ", Path("/m"), None), "A B")

    def test_every_label_can_be_told(self):
        """A label given in bytes that are not UTF-8 is refused, and a remote's name of such bytes is told with a mark in
        their place: with either as it was, each answer that holds the label failed."""
        for name in odd_names():
            with self.subTest(name=ascii(name)):
                given = startup.run_label(name[:20], Path("/m"), None)
                self.assertEqual(isinstance(given, StartupRefused), not is_text(name[:20]))
                found = startup.run_label(None, Path("/m"), "ssh://git@example.com/x/%s.git" % name)
                self.assertTrue(is_text(found))
                self.assertLessEqual(len(found), startup.LABEL_MAX)

    def test_accent_given_lowercased_or_picked(self):
        """--accent is lowercased when #rrggbb, refused otherwise; absent, the label picks one from the palette."""
        self.assertEqual(startup.run_accent("#ABCDEF", "x"), "#abcdef")
        self.assertEqual(startup.run_accent("red", "x"), StartupRefused("--accent must be in #rrggbb form: red"))
        self.assertEqual(startup.run_accent(None, "A-DEMO"), startup.pick_accent("A-DEMO"))
        self.assertIn(startup.run_accent(None, "A-DEMO"), config.ACCENT_PALETTE)


class Summary(unittest.TestCase):
    """summary_lines(): the startup summary on stdout."""

    def test_single_document_on_loopback(self):
        """The main file for a single document, the loopback address note, access lines as given, pdf.js found; the label
        line ends with the interface language - the browser's without --ui-lang."""
        c = run_config(Path("/m"), Path("/m/main.tex"), Path("/s"), port=18300, pdfjs_dir=Path("/p"))
        self.assertEqual(
            startup.summary_lines(c, False, ["auth        x"], True),
            [
                "manuscript  /m/main.tex",
                "label       원고 (#1d4ed8) - no git origin, using the folder name as default; ui-lang=browser",
                "state       /s",
                "address     http://127.0.0.1:18300/   (external exposure only via tailscale serve)",
                "auth        x",
                "pdf.js      /p (vector rendering)",
            ],
        )

    def test_the_address_line_names_the_way_in_of_the_run_s_identity_mode(self):
        """Only the tailscale mode is opened with tailscale serve: behind a proxy it would hand the tailnet a server that
        believes the proxy's headers, and a local run is for this computer."""
        ways = {
            "tailscale": "(external exposure only via tailscale serve)",
            "trusted-proxy": "(reached only through the proxy that signs people in)",
            "local": "(for this computer only)",
        }
        for auth, way in ways.items():
            c = run_config(Path("/m"), Path("/m/main.tex"), Path("/s"), port=18300, auth=auth)
            line = startup.summary_lines(c, False, [], True)[3]
            self.assertEqual(line, "address     http://127.0.0.1:18300/   " + way)

    def test_documents_ipv6_and_optional_features(self):
        """The folder under --doc, a bracketed IPv6 address, allow, --no-origin-check, --git-pull, missing pdf.js, and
        --ui-lang ko at the label line's end."""
        c = run_config(
            Path("/m"),
            Path("/m/main.tex"),
            Path("/s"),
            port=18301,
            bind="::",
            repo="git@example.com:y.git",
            allow=frozenset({"b", "a"}),
            origin_check=False,
            git_pull=True,
            agent_loopback=False,
            ui_lang="ko",
        )
        self.assertEqual(
            startup.summary_lines(c, True, [], False),
            [
                "manuscript  /m",
                "label       원고 (#1d4ed8); ui-lang=ko",
                "state       /s",
                "address     http://[::]:18301/",
                "allow       a, b",
                "warning     --no-origin-check: Host/Origin checking is off (no DNS rebinding defense)",
                "git-pull    checks main right after startup and every 60 seconds, rebuilding the PDF on a new commit",
                "warning     pdf.js is missing (None) - the viewer falls back to PNG",
            ],
        )


class UiLang(unittest.TestCase):
    """--ui-lang: the instance's default interface language for the viewer (docs/handbook/operations.md §실행 인자)."""

    def test_ui_lang_takes_ko_or_en_and_is_none_without_it(self):
        """ko and en parse; without the option there is no default (None - the browser's language decides)."""
        self.assertEqual([parse("--ui-lang", v).ui_lang for v in ("ko", "en")], ["ko", "en"])
        self.assertIsNone(parse().ui_lang)

    def test_any_other_ui_lang_is_a_usage_error(self):
        """fr, KO and the empty value are refused by the parser (choices), so no other value reaches the page."""
        for bad in ("fr", "KO", ""):
            with self.subTest(bad=bad), mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                parse("--ui-lang", bad)

    def test_the_run_settings_carry_it(self):
        """configure_run puts the option into RunConfig.ui_lang, None when it was not given."""
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "ms"
            src.mkdir()
            (src / "main.tex").write_text(TEX, encoding="utf-8")
            for argv, want in ((["--ui-lang", "en"], "en"), ([], None)):
                with self.subTest(argv=argv):
                    a = ps.build_arg_parser().parse_args(
                        ["--manuscript", str(src), "--state-dir", str(Path(d) / "st"), "--no-build", *argv]
                    )
                    got = ps.configure_run(a, DEFAULT_ACCESS)
                    assert isinstance(got, ps.RunStart), got
                    self.assertEqual(got.config.ui_lang, want)


class DocBuildArgs(unittest.TestCase):
    """--doc-build KEY=PATH (docs/adr/0059-figure-document-builds.md D1): repeatable, empty by default; configure_run
    gives the accepted command to its figure document and refuses to start on a bad one, after the state folder was
    made (the tree's bounds need it). The rules themselves are administration/tests/test_serve_documents.py."""

    def test_the_option_repeats_and_defaults_to_none(self):
        """No value: an empty list; each value is kept in order."""
        self.assertEqual(parse().doc_build, [])
        self.assertEqual(parse("--doc-build", "a=x", "--doc-build", "b=y").doc_build, ["a=x", "b=y"])

    def test_the_run_gives_the_command_to_its_figure_document_or_refuses_to_start(self):
        """An executable of the tree reaches the figure document's build_command; a path without the execute bit is
        StartupRefused naming --doc-build."""
        with tempfile.TemporaryDirectory() as d:
            src = Path(d).resolve() / "ms"
            (src / "figs").mkdir(parents=True)
            (src / "main.tex").write_text(TEX, encoding="utf-8")
            (src / "figs" / "figures.limnmap.json").write_text("{}", encoding="utf-8")
            for name, mode in (("build.sh", 0o755), ("plain.sh", 0o644)):
                (src / "figs" / name).write_text("#!/bin/sh\n", encoding="utf-8")
                (src / "figs" / name).chmod(mode)
            base = ["--manuscript", str(src), "--state-dir", str(Path(d) / "st"), "--no-build"]
            base += ["--doc", "ms=본문:main.tex", "--doc", "fig=그림:figs/figures.limnmap.json"]
            got = ps.configure_run(
                ps.build_arg_parser().parse_args([*base, "--doc-build", "fig=figs/build.sh"]), DEFAULT_ACCESS
            )
            assert isinstance(got, ps.RunStart), got
            self.assertEqual([doc.build_command for doc in got.docs or []], [None, Path("figs/build.sh")])
            refused = ps.configure_run(
                ps.build_arg_parser().parse_args([*base, "--doc-build", "fig=figs/plain.sh"]), DEFAULT_ACCESS
            )
            self.assertIsInstance(refused, StartupRefused)
            self.assertIn("--doc-build fig", refused.message)

    def test_a_fresh_clone_starts_without_its_figure_map_only_with_a_build_command(self):
        """No figs/out yet (ADR-0059 D8): with --doc-build for fig the run starts and fig carries its command; without
        it, startup is refused naming the missing map, as before."""
        with tempfile.TemporaryDirectory() as d:
            src = Path(d).resolve() / "ms"
            (src / "figs").mkdir(parents=True)
            (src / "main.tex").write_text(TEX, encoding="utf-8")
            (src / "figs" / "build.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (src / "figs" / "build.sh").chmod(0o755)
            base = ["--manuscript", str(src), "--state-dir", str(Path(d) / "st"), "--no-build"]
            base += ["--doc", "ms=본문:main.tex", "--doc", "fig=그림:figs::out/figures.limnmap.json"]
            got = ps.configure_run(
                ps.build_arg_parser().parse_args([*base, "--doc-build", "fig=figs/build.sh"]), DEFAULT_ACCESS
            )
            assert isinstance(got, ps.RunStart), got
            self.assertEqual([doc.build_command for doc in got.docs or []], [None, Path("figs/build.sh")])
            refused = ps.configure_run(ps.build_arg_parser().parse_args(base), DEFAULT_ACCESS)
            self.assertIsInstance(refused, StartupRefused)
            self.assertIn("figures.limnmap.json", refused.message)


class UnusableStateFolder(unittest.TestCase):
    """A --state-dir that cannot be made or written stops the start with one line that names it and the OS's reason."""

    def setUp(self):
        """A manuscript and the folder the state folders are put in."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "main.tex").write_text(TEX, encoding="utf-8")

    def test_a_folder_that_cannot_be_made_is_refused(self):
        """The state folder's place is taken by a file, or lies under one."""
        taken = self.root / "taken"
        taken.write_text("a file\n", encoding="utf-8")
        for state in (taken, taken / "state"):
            with self.subTest(state=state.name):
                argv = ["--manuscript", str(self.root), "--state-dir", str(state), "--no-build"]
                got = ps.configure_run(ps.build_arg_parser().parse_args(argv), DEFAULT_ACCESS)
                assert isinstance(got, StartupRefused), got
                self.assertEqual(got.status, 1)
                self.assertTrue(got.message.startswith("limn serve: cannot use the state folder %s: " % state))

    @unittest.skipIf(os.geteuid() == 0, "root writes into a read-only directory")
    def test_a_folder_that_cannot_be_written_is_refused(self):
        """The folder is there but its lock file cannot be made."""
        state = self.root / "state"
        state.mkdir(mode=0o500)
        self.addCleanup(state.chmod, 0o700)
        self.assertEqual(
            ps.hold_state(state),
            StartupRefused("limn serve: cannot use the state folder %s: Permission denied" % state),
        )

    def test_a_file_system_without_locks_is_named_as_the_reason(self):
        """The lock on the folder is refused because its file system has none (some network and FUSE mounts): the
        refusal says so and what to do, where the OS's words alone ("Operation not supported") name neither. Any
        other refusal of the lock keeps the OS's words."""
        state = self.root / "state"
        plain = "limn serve: cannot use the state folder %s: " % state
        advice = "its file system has no file locks (%s); give a --state-dir on a local disk"
        for number in (errno.ENOLCK, errno.EOPNOTSUPP, errno.ENOSYS):
            words = os.strerror(number)
            refused = mock.patch.object(files.fcntl, "flock", side_effect=OSError(number, words))
            with self.subTest(errno=errno.errorcode[number]), refused:
                self.assertEqual(ps.hold_state(state), StartupRefused(plain + advice % words))
        with mock.patch.object(files.fcntl, "flock", side_effect=OSError(errno.EIO, "Input/output error")):
            self.assertEqual(ps.hold_state(state), StartupRefused(plain + "Input/output error"))


class ManuscriptThroughALink(unittest.TestCase):
    """--manuscript given through a link (macOS's /var -> /private/var, a linked projects folder) is registered as the
    folder it leads to, and so is every document's folder and main file: the changes view places a pin and its
    recorded changes under the registered root as they are (limn.pins.location.lookup.recorded_place), and the server
    resolves a file it checks, so the two must be one coordinate system."""

    def test_the_run_and_its_documents_are_registered_resolved(self):
        """A link to the manuscript folder: the run's src and main, and a --doc document's registered folder and file,
        are the resolved paths, below the run's src. Mutation: drop the .resolve() of configure_run's manuscript -> the
        run's src is the link, fails."""
        with tempfile.TemporaryDirectory() as d:
            real = Path(d).resolve() / "real"
            (real / "notes").mkdir(parents=True)
            (real / "main.tex").write_text(TEX, encoding="utf-8")
            (real / "notes" / "plan.md").write_text("# Plan\n", encoding="utf-8")
            link = Path(d) / "link"
            link.symlink_to(real, target_is_directory=True)
            for docs, main in (
                ([], real / "main.tex"),
                (["--doc", "nt=Notes:notes/plan.md"], real / "notes" / "plan.md"),
            ):
                with self.subTest(docs=docs):
                    a = ps.build_arg_parser().parse_args(
                        ["--manuscript", str(link), "--state-dir", str(Path(d) / "st"), "--no-build", *docs]
                    )
                    got = ps.configure_run(a, DEFAULT_ACCESS)
                    assert isinstance(got, ps.RunStart), got
                    self.assertEqual(got.config.src, real)
                    self.assertEqual(got.config.main, main)  # with --doc, the first document's file
                    for doc in got.docs or []:
                        self.assertEqual(doc.registered_main, real / "notes" / "plan.md")
                        self.assertEqual(doc.registered_src.relative_to(got.config.src), Path("notes"))


class DocumentClaims(unittest.TestCase):
    """configure_run follows the repository's .limn/claims.json (docs/adr/0058-document-claims.md): a document another
    instance claims refuses the start before the state folder is made; the claimed instance starts by its
    --instance-url (or $LIMN_INSTANCE_URL, which limn run sets) or a --public-host; a claims file that cannot be used
    only warns. The rules and messages are pinned in src/limn/administration/tests/test_document_claims.py."""

    def setUp(self):
        """A repository (a folder holding .git with a HEAD) whose manuscript folder paper holds main.tex."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve() / "repo"
        (self.repo / "paper").mkdir(parents=True)
        (self.repo / ".git").mkdir()
        (self.repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (self.repo / "paper" / "main.tex").write_text(TEX, encoding="utf-8")
        self.state = Path(self.tmp.name) / "st"

    def claim(self, url: str) -> None:
        """Write a claims file naming url as the instance of paper/main.tex."""
        (self.repo / ".limn").mkdir(exist_ok=True)
        (self.repo / ".limn" / "claims.json").write_text(
            '{"format": "limn-claims/1", "instances": [{"url": "%s", "label": "Paper", "documents": '
            '["paper/main.tex"]}]}' % url,
            encoding="utf-8",
        )

    def run_with(self, *argv: str, env: dict[str, str] | None = None) -> object:
        """configure_run of a command line serving paper with argv (environment env while parsing)."""
        with mock.patch.dict(os.environ, env or {}, clear=False):
            if env is None:
                os.environ.pop("LIMN_INSTANCE_URL", None)
            a = ps.build_arg_parser().parse_args(
                ["--manuscript", str(self.repo / "paper"), "--state-dir", str(self.state), "--no-build", *argv]
            )
        with mock.patch("sys.stdout"), mock.patch("sys.stderr") as err:
            got = ps.configure_run(a, startup.access_options(a))
        self.err = "".join(c.args[0] for c in err.write.call_args_list)
        return got

    def test_a_document_claimed_elsewhere_refuses_before_the_state_folder_is_made(self):
        self.claim("https://host.example.ts.net:18011/")
        got = self.run_with("--instance-url", "https://box.example.ts.net:18012/")
        assert isinstance(got, StartupRefused), got
        self.assertIn("paper/main.tex (main): claimed by https://host.example.ts.net:18011/ (Paper)", got.message)
        self.assertEqual(got.status, CLAIMS_REFUSED_STATUS)
        self.assertFalse(self.state.exists())

    def test_the_claimed_instance_starts_by_url_environment_or_public_host(self):
        self.claim("https://host.example.ts.net:18011/")
        self.assertIsInstance(self.run_with("--instance-url", "https://host.example.ts.net:18011"), ps.RunStart)
        self.assertIsInstance(
            self.run_with(env={"LIMN_INSTANCE_URL": "https://host.example.ts.net:18011/"}), ps.RunStart
        )
        self.assertIsInstance(self.run_with("--public-host", "host.example.ts.net:18011"), ps.RunStart)
        self.assertIsInstance(self.run_with(), StartupRefused)  # neither: never the claimed instance

    def test_a_figure_document_awaiting_its_map_is_judged_by_the_maps_path(self):
        """A figure document with a build command starts before its map exists (a fresh clone, docs/adr/0059-figure-
        document-builds.md D8): it is judged by the map's path below the repository like any served document."""
        (self.repo / "paper" / "figs").mkdir()
        (self.repo / "paper" / "figs" / "build.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (self.repo / "paper" / "figs" / "build.sh").chmod(0o755)
        (self.repo / ".limn").mkdir()
        (self.repo / ".limn" / "claims.json").write_text(
            '{"format": "limn-claims/1", "instances": [{"url": "https://host.example.ts.net:18011/", "documents": '
            '["paper/figs/out/figures.limnmap.json"]}]}',
            encoding="utf-8",
        )
        served = ("--doc", "ms=M:main.tex", "--doc", "fig=F:figs::out/figures.limnmap.json")
        built = ("--doc-build", "fig=figs/build.sh")
        got = self.run_with(*served, *built, "--instance-url", "https://box.example.ts.net:18012/")
        assert isinstance(got, StartupRefused), got
        self.assertIn(
            "paper/figs/out/figures.limnmap.json (fig): claimed by https://host.example.ts.net:18011/", got.message
        )
        self.assertFalse(self.state.exists())
        self.assertIsInstance(
            self.run_with(*served, *built, "--instance-url", "https://host.example.ts.net:18011/"), ps.RunStart
        )

    def test_ignore_claims_warns_and_starts(self):
        self.claim("https://host.example.ts.net:18011/")
        self.assertIsInstance(self.run_with("--ignore-claims"), ps.RunStart)
        self.assertIn("WARNING: --ignore-claims", self.err)

    def test_an_unusable_claims_file_warns_and_starts(self):
        (self.repo / ".limn").mkdir()
        (self.repo / ".limn" / "claims.json").write_text("{", encoding="utf-8")
        self.assertIsInstance(self.run_with(), ps.RunStart)
        self.assertIn("cannot be used", self.err)

    def test_without_claims_nothing_changes(self):
        self.assertIsInstance(self.run_with(), ps.RunStart)
        self.assertEqual(self.err, "")

    def test_a_real_serve_process_exits_with_the_refusal(self):
        """limn serve as a process that knows its address: its own status (CLAIMS_REFUSED_STATUS, which limn@.service
        does not restart into), the refusal on stderr, no traceback, nothing listening."""
        self.claim("https://host.example.ts.net:18011/")
        env = dict(os.environ, PYTHONPATH=str(SRC.parent))
        env.pop("LIMN_INSTANCE_URL", None)
        r = subprocess.run(
            [
                sys.executable,
                "-m",
                "limn",
                "serve",
                "--manuscript",
                str(self.repo / "paper"),
                "--state-dir",
                str(self.state),
                "--no-build",
                "--instance-url",
                "https://box.example.ts.net:18012/",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
            check=False,
        )
        self.assertEqual(r.returncode, CLAIMS_REFUSED_STATUS, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("limn: refusing to start: a document is claimed by another Limn instance", r.stderr)
        self.assertFalse(self.state.exists())


def _fits(value: object, hint: object) -> bool:
    """Whether value is of the declared type hint: a class, a Literal, a list of one of them, or a union with None."""
    origin, inner = typing.get_origin(hint), typing.get_args(hint)
    if origin is typing.Literal:
        return value in inner
    if origin is list:
        return isinstance(value, list) and all(_fits(item, inner[0]) for item in value)
    if inner:
        return any(_fits(value, one) for one in inner)
    return type(value) is hint


def declared_options() -> dict[str, object]:
    """The type that ServeOptions declares for each option."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(args.ServeOptions.__init__)))
    return {
        node.target.attr: eval(ast.unparse(node.annotation), vars(args))
        for node in ast.walk(tree)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Attribute)
    }


class Parser(unittest.TestCase):
    """serve_parser(): the command line takes the server's description, version and --float-envs default."""

    def test_a_resolution_and_a_build_limit_are_positive_numbers(self):
        """--dpi 0 started a server whose pages never came: every read of the document answered 500. It, a negative one
        and a build limit no build can meet are usage errors, before anything is written."""
        for option in ("--dpi", "--build-timeout"):
            for value in ("0", "-150", "1.5"):
                with (
                    self.subTest(option=option, value=value),
                    mock.patch("sys.stderr", new_callable=io.StringIO) as said,
                    self.assertRaises(SystemExit),
                ):
                    parse(option, value)
                self.assertIn("%s: must be a positive integer" % option, said.getvalue())
        self.assertEqual((parse("--dpi", "200").dpi, parse("--build-timeout", "60").build_timeout), (200, 60))

    def test_the_declared_options_are_those_of_the_parser(self):
        """ServeOptions names every option and no other, a command line without options leaves what it says, and one
        with all of them is of the declared types: nothing else checks what argparse fills in."""
        ap = args.serve_parser("d", "v", "e")
        declared = declared_options()
        actions = [a for a in ap._actions if a.dest not in ("help", "version")]
        self.assertEqual(sorted(declared), sorted({a.dest for a in actions}))
        given: list[str] = []
        for a in actions:
            if a.option_strings != ["--no-agent-loopback"]:
                value = str(next(iter(a.choices))) if a.choices else "7"
                given += [a.option_strings[0], *([] if a.nargs == 0 else [value])]
        for argv in (["--manuscript", "m"], given, ["--manuscript", "m", "--no-agent-loopback"]):
            parsed = ap.parse_args(argv, args.ServeOptions("e"))
            self.assertEqual(vars(parsed), vars(ap.parse_args(argv)))
            for name, hint in declared.items():
                with self.subTest(argv=argv[2:3], option=name):
                    self.assertTrue(_fits(getattr(parsed, name), hint), (getattr(parsed, name), hint))

    def test_given_values_reach_help_version_and_defaults(self):
        """What the composition root passes is what `limn serve --help` / --version show and --float-envs defaults to."""
        ap = args.serve_parser("Limn test line", "limn 9.9", "figure,table")
        self.assertEqual(ap.description, "Limn test line")
        self.assertEqual(ap.parse_args(["--manuscript", "m"]).float_envs, "figure,table")
        self.assertIn("(%d characters or fewer)" % startup.LABEL_MAX, " ".join(ap.format_help().split()))
        with mock.patch.dict(os.environ, {"LIMN_AGENT_TOKEN_FILE": "/x/t.token"}):
            self.assertEqual(
                args.serve_parser("d", "v", "e").parse_args(["--manuscript", "m"]).agent_token_file, "/x/t.token"
            )
        with mock.patch.dict(os.environ, {"LIMN_INSTANCE_URL": "https://host.example.ts.net:18011/"}):
            parsed = args.serve_parser("d", "v", "e").parse_args(["--manuscript", "m"])
            self.assertEqual(parsed.instance_url, "https://host.example.ts.net:18011/")
            self.assertFalse(parsed.ignore_claims)


# ---------------------------------------------------------------- instance label (§Running multiple manuscript instances at once)


# Each origin URL shape and what the server keeps of it (redact_remote_url). The same table drives the shell's
# redaction in src/limn/administration/tests/test_instances_commands.sh (limn snippet); keep the two in step.
REMOTE_URL_REDACTIONS = [
    ("https://x-access-token:ghp_FAKE123@github.com/example/paper.git", "https://github.com/example/paper.git"),
    ("https://ghp_FAKE123@github.com/example/paper.git", "https://github.com/example/paper.git"),
    ("https://user:p@ss@word@git.example.com:8443/paper.git", "https://git.example.com:8443/paper.git"),
    ("http://alice@[::1]:3000/paper", "http://[::1]:3000/paper"),
    ("ssh://git@github.com/example/paper.git", "ssh://git@github.com/example/paper.git"),
    ("ssh://git:secret@github.com:2222/example/paper.git", "ssh://git@github.com:2222/example/paper.git"),
    ("git+ssh://git:secret@host/paper.git", "git+ssh://git@host/paper.git"),
    ("SSH://git:secret@host/paper.git", "SSH://git@host/paper.git"),
    ("git@github.com:example/paper.git", "git@github.com:example/paper.git"),
    ("https://github.com/example/paper.git", "https://github.com/example/paper.git"),
    ("https://github.com/example/p@per.git", "https://github.com/example/p@per.git"),
    ("/srv/git/paper.git", "/srv/git/paper.git"),
    ("file:///srv/git/paper.git", "file:///srv/git/paper.git"),
]


class RedactRemoteUrl(unittest.TestCase):
    """The origin URL the server keeps and shows to every reader carries no credentials (docs/adr/0062)."""

    def test_each_url_shape(self):
        """user:password@ goes from URLs with a scheme; an ssh user name stays (an account, not a secret); scp-style
        remotes, local paths and URLs without user info, including an '@' in the path, are kept as they are."""
        for url, kept in REMOTE_URL_REDACTIONS:
            self.assertEqual(startup.redact_remote_url(url), kept, url)

    @given(
        scheme=st.sampled_from(["http", "https", "ftp", "ssh", "git+ssh"]),
        user=st.text(st.characters(blacklist_characters=":/?#[]", blacklist_categories=("Cs", "Cc")), min_size=1),
        secret=st.text(st.characters(blacklist_characters="/?#", blacklist_categories=("Cs", "Cc")), min_size=6),
        path=st.text(st.characters(blacklist_characters="#?", blacklist_categories=("Cs", "Cc")), max_size=20),
    )
    def test_no_password_survives_and_redaction_is_stable(self, scheme, user, secret, path):
        """For any URL with user:secret@, the kept authority is the host alone (an ssh scheme: user@host), the path is
        kept as it was, and redacting again changes nothing."""
        url = "%s://%s:%s@host.example:22/%s" % (scheme, user, secret, path)
        kept = startup.redact_remote_url(url)
        authority = "%s@host.example:22" % user if scheme in startup.SSH_SCHEMES else "host.example:22"
        self.assertEqual(kept, "%s://%s/%s" % (scheme, authority, path))
        self.assertEqual(startup.redact_remote_url(kept), kept)

    def test_the_server_keeps_the_redacted_origin(self):
        """git_remote_url, what /api/meta, pins.md and the default label read, hands out the redacted value."""
        if not shutil.which("git"):
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "repo"
            src.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=src, check=True)
            url = "https://x-access-token:ghp_FAKE123@github.com/example/paper-x.git"
            subprocess.run(["git", "remote", "add", "origin", url], cwd=src, check=True)
            self.assertEqual(startup.git_remote_url(src), "https://github.com/example/paper-x.git")
            self.assertEqual(startup.default_label(src, startup.git_remote_url(src)), "paper-x")

    def test_the_run_settings_hold_no_credentials(self):
        """configure_run, the one place a run's settings are made, keeps the redacted origin as RunConfig.repo - the
        value /api/meta's repo and both pins.md headers read - and nothing of the token anywhere in the settings."""
        if not shutil.which("git"):
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "ms"
            src.mkdir()
            (src / "main.tex").write_text(TEX, encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=src, check=True)
            url = "https://x-access-token:ghp_FAKE123@github.com/example/paper-x.git"
            subprocess.run(["git", "remote", "add", "origin", url], cwd=src, check=True)
            a = ps.build_arg_parser().parse_args(
                ["--manuscript", str(src), "--state-dir", str(Path(d) / "st"), "--no-build"]
            )
            got = ps.configure_run(a, DEFAULT_ACCESS)
            assert isinstance(got, ps.RunStart), got
            self.assertEqual(got.config.repo, "https://github.com/example/paper-x.git")
            self.assertEqual(got.config.label, "paper-x")
            self.assertNotIn("FAKE123", repr(got.config))


class RepoNameFromUrl(unittest.TestCase):
    """Repository names derive consistently from HTTPS, SSH, and scp-style remotes."""

    def test_https_url(self):
        self.assertEqual(startup.repo_name_from_url("https://github.com/example-lab/paper-a.git"), "paper-a")

    def test_ssh_url_with_path(self):
        self.assertEqual(startup.repo_name_from_url("git@github.com:example-lab/paper-a.git"), "paper-a")

    def test_scp_style_without_slash(self):
        self.assertEqual(startup.repo_name_from_url("git@host:reponame.git"), "reponame")

    def test_no_git_suffix(self):
        self.assertEqual(startup.repo_name_from_url("https://github.com/org/name"), "name")

    def test_trailing_slash(self):
        self.assertEqual(startup.repo_name_from_url("https://github.com/org/name/"), "name")


class DefaultLabel(unittest.TestCase):
    """Startup labels prefer the remote repository name and fall back to the folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_uses_repo_name_when_remote_given(self):
        src = self.root / "some-checkout-dir"
        src.mkdir()
        self.assertEqual(startup.default_label(src, "git@github.com:example-lab/paper-a.git"), "paper-a")

    def test_falls_back_to_folder_name_without_remote(self):
        src = self.root / "my-manuscript"
        src.mkdir()
        self.assertEqual(startup.default_label(src, None), "my-manuscript")

    def test_git_remote_url_none_when_not_a_repo(self):
        if not shutil.which("git"):
            self.skipTest("git not available")
        src = self.root / "plain-dir"
        src.mkdir()
        self.assertIsNone(startup.git_remote_url(src))

    def test_git_remote_url_reads_origin(self):
        if not shutil.which("git"):
            self.skipTest("git not available")
        src = self.root / "repo"
        src.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=src, check=True)
        subprocess.run(["git", "remote", "add", "origin", "git@example.com:org/paper-x.git"], cwd=src, check=True)
        self.assertEqual(startup.git_remote_url(src), "git@example.com:org/paper-x.git")
        self.assertEqual(startup.default_label(src, startup.git_remote_url(src)), "paper-x")


class LabelValidation(unittest.TestCase):
    """Instance labels normalize whitespace and reject values outside length limits."""

    def test_strips_and_collapses_whitespace(self):
        self.assertEqual(startup.clean_label("  A-DEMO  "), "A-DEMO")
        self.assertEqual(startup.clean_label("A\nDEMO"), "A DEMO")

    def test_empty_becomes_default_placeholder(self):
        self.assertEqual(startup.clean_label(""), "원고")
        self.assertEqual(startup.clean_label(None), "원고")

    def test_over_length_is_refused(self):
        """An explicit --label over LABEL_MAX refuses to start (main() prints the message and exits)."""
        refused = startup.clean_label("x" * (startup.LABEL_MAX + 1))
        self.assertIsInstance(refused, StartupRefused)
        self.assertTrue(refused.message.startswith("--label must be %d characters or fewer" % startup.LABEL_MAX))

    def test_exactly_max_length_ok(self):
        v = "x" * startup.LABEL_MAX
        self.assertEqual(startup.clean_label(v), v)


class AccentValidation(unittest.TestCase):
    """Accent colors validate their format and derive deterministically from labels."""

    def test_valid_format(self):
        self.assertTrue(startup.valid_accent("#1d4ed8"))
        self.assertTrue(startup.valid_accent("#AABBCC"))

    def test_invalid_formats_rejected(self):
        """Only # and six hexadecimal digits are a colour."""
        for bad in ("1d4ed8", "#1d4ed", "#1d4ed8ff", "#gggggg", "red", ""):
            self.assertFalse(startup.valid_accent(bad))

    def test_pick_accent_is_deterministic_for_same_label(self):
        a = startup.pick_accent("A-DEMO")
        b = startup.pick_accent("A-DEMO")
        self.assertEqual(a, b)
        self.assertIn(a, config.ACCENT_PALETTE)

    def test_pick_accent_differs_for_different_labels_usually(self):
        # the palette has 8 colors so a 100% guarantee isn't possible, but if a handful of different
        # labels all cluster onto the same color, the hash distribution is broken.
        colors = {startup.pick_accent(lbl) for lbl in ("A-DEMO", "paper-b", "grant-2026", "thesis")}
        self.assertGreater(len(colors), 1)


class DocArgs(unittest.TestCase):
    """Document arguments resolve build roots and reject malformed or unsafe paths."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ms = Path(self.tmp.name) / "repo"
        (self.ms / "manuscript" / "2nd").mkdir(parents=True)
        (self.ms / "manuscript" / "2nd" / "m.tex").write_text(FIXTURE_TEX, encoding="utf-8")
        (self.ms / "sub" / "rr").mkdir(parents=True)
        (self.ms / "sub" / "rr" / "rr.tex").write_text(FIXTURE_TEX, encoding="utf-8")
        (self.ms / "sub" / "review.pdf").write_bytes(MINI_PDF)
        (self.ms / "notes.xlsx").write_text("x")
        (Path(self.tmp.name) / "outside.tex").write_text(FIXTURE_TEX)
        self.paths = RunPaths(self.ms, self.ms / "main.tex", Path(self.tmp.name) / "st")

    def tearDown(self):
        self.tmp.cleanup()

    def test_simple_tex_uses_its_folder_as_build_root(self):
        d = startup_documents.parse_doc_arg("rr=답변서:sub/rr/rr.tex", self.ms)
        self.assertEqual((d["key"], d["name"], d["kind"]), ("rr", "답변서", "tex"))
        self.assertEqual(d["src"], (self.ms / "sub" / "rr").resolve())
        self.assertEqual(d["main"], (self.ms / "sub" / "rr" / "rr.tex").resolve())

    def test_extended_form_sets_build_root_separately(self):
        d = startup_documents.parse_doc_arg("ms=본문:manuscript::2nd/m.tex", self.ms)
        self.assertEqual(d["src"], (self.ms / "manuscript").resolve())
        self.assertEqual(d["main"], (self.ms / "manuscript" / "2nd" / "m.tex").resolve())
        doc = startup_documents.make_docs(["ms=본문:manuscript::2nd/m.tex"], self.ms, self.paths)[0]
        self.assertEqual(doc.main_rel, Path("2nd/m.tex"))
        # latexmk runs from the folder that holds the main file
        self.assertEqual(doc.out, self.paths.state / "docs" / "ms" / "build" / "2nd")

    def test_pdf_is_view_only(self):
        d = startup_documents.parse_doc_arg("rv=리뷰어 코멘트:sub/review.pdf", self.ms)
        self.assertEqual(d["kind"], "pdf")
        self.assertEqual(d["name"], "리뷰어 코멘트")  # a space inside the name is kept as-is

    def test_absolute_path_inside_manuscript_is_accepted(self):
        d = startup_documents.parse_doc_arg("rr=답변서:%s" % (self.ms / "sub" / "rr" / "rr.tex"), self.ms)
        self.assertEqual(d["kind"], "tex")

    def test_a_path_names_the_file_that_has_that_name(self):
        """Every name a file can have opens that file: white space at its start, which was taken off, is part of it when
        a file of that name is there, and is still a slip of the hand when none is."""
        for name in filter(is_text, odd_names()):
            for written in (name + ".md", "sub/" + name + ".md", "sub::" + name + ".limnmap.json"):
                path = self.ms / written.replace("::", "/")
                if ("::" in written and "::" in name) or len(os.fsencode(path.name)) > 255:
                    continue
                try:
                    path.write_text("{}\n", encoding="utf-8")
                except OSError:
                    continue
                with self.subTest(written=written):
                    got = startup_documents.parse_doc_arg("m=Notes:" + written, self.ms)
                    self.assertEqual(got["main"], path.resolve())
        self.assertEqual(
            startup_documents.parse_doc_arg("m=Notes: sub/rr/rr.tex ", self.ms)["main"],
            (self.ms / "sub" / "rr" / "rr.tex").resolve(),
        )

    def test_a_display_name_that_is_not_utf8_is_refused(self):
        """Served, it made every answer that lists the documents fail."""
        got = startup_documents.parse_doc_arg("rr=r\udce9:sub/rr/rr.tex", self.ms)
        self.assertEqual(got, DocNameNotText("rr", "r\udce9"))
        self.assertEqual(
            startup_documents.doc_refusal_message(got), "--doc rr: the display name is not valid UTF-8: 'r\\udce9'"
        )

    def test_rejects_bad_specs(self):
        """Each malformed --doc returns the refusal naming the first rule it breaks (never raises), and
        doc_refusal_message says it in English, the language of the command line."""
        ms = self.ms.resolve()
        rr, m2 = ms / "sub" / "rr", ms / "manuscript"
        name41 = "가" * 41
        cases = [
            (
                "rr답변서:sub/rr/rr.tex",
                DocNotKeyed("rr답변서:sub/rr/rr.tex"),
                "--doc takes <key>=<display name>:<path>: 'rr답변서:sub/rr/rr.tex'",
            ),
            ("RR=답변서:sub/rr/rr.tex", DocKeyInvalid("RR"), "a --doc key is 1 to 24 of a-z, 0-9 and '-': 'RR'"),
            (
                "a" * 25 + "=x:sub/rr/rr.tex",
                DocKeyInvalid("a" * 25),
                "a --doc key is 1 to 24 of a-z, 0-9 and '-': '%s'" % ("a" * 25),
            ),
            (
                "rr=답변서",
                DocNameUnseparated("rr", "rr=답변서"),
                "--doc rr: no ':' between the display name and the path: 'rr=답변서'",
            ),
            ("rr=:sub/rr/rr.tex", DocNameEmpty("rr"), "--doc rr: the display name is empty"),
            (
                "rr=" + name41 + ":sub/rr/rr.tex",
                DocNameTooLong("rr", name41),
                "--doc rr: the display name must be 40 characters or fewer: '%s'" % name41,
            ),
            ("rr=답변서:", DocPathEmpty("rr"), "--doc rr: the path is empty"),
            (
                "rr=답변서:../outside.tex",
                DocOutsideManuscript("rr", "path", ms, ms.parent / "outside.tex"),
                "--doc rr: the path is outside --manuscript (%s): %s" % (ms, ms.parent / "outside.tex"),
            ),
            (
                "ms=본문:..::outside.tex",
                DocOutsideManuscript("ms", "root", ms, ms.parent),
                "--doc ms: the build root is outside --manuscript (%s): %s" % (ms, ms.parent),
            ),
            (
                "rr=답변서:sub/rr/none.tex",
                DocFileMissing("rr", rr / "none.tex"),
                "--doc rr: the file does not exist: %s" % (rr / "none.tex"),
            ),
            (
                "rr=답변서:notes.xlsx",
                DocKindUnknown("rr", ms / "notes.xlsx"),
                "--doc rr: only .tex (LaTeX), .typ (Typst), .hwp or .hwpx (HWP), .docx (Word), .pdf (view-only), .limnmap.json (figure), .md (Markdown) or a text suffix (%s) are accepted: %s"
                % (" ".join(sorted(TEXT_SUFFIXES)), ms / "notes.xlsx"),
            ),
            (
                "rv=코멘트:sub::review.pdf",
                DocExtendedWrongKind("rv", ms / "sub" / "review.pdf"),
                "--doc rv: the '::' form is only for LaTeX (.tex) and Typst (.typ) documents and figure maps (.limnmap.json): %s"
                % (ms / "sub" / "review.pdf"),
            ),
            (
                "ms=본문:manuscript::../outside.tex",
                DocMainOutsideRoot("ms", ms / "outside.tex"),
                "--doc ms: the main file is outside the build root: %s" % (ms / "outside.tex"),
            ),
            (
                "ms=본문:manuscript::/abs/m.tex",
                DocMainAbsolute("ms", Path("/abs/m.tex")),
                "--doc ms: the main file after '::' must be relative to the build root: /abs/m.tex",
            ),
            (
                "ms=본문:manuscript::2nd/m.tex::x",
                DocExtendedMalformed("ms", "manuscript::2nd/m.tex::x"),
                "--doc ms: the '::' form is one <build root>::<main file>: 'manuscript::2nd/m.tex::x'",
            ),
            (
                "ms=본문:nope::2nd/m.tex",
                DocRootMissing("ms", ms / "nope"),
                "--doc ms: the build root folder does not exist: %s" % (ms / "nope"),
            ),
        ]
        for spec, refusal, message in cases:
            with self.subTest(spec):
                got = startup_documents.parse_doc_arg(spec, self.ms)
                self.assertEqual(got, refusal)
                self.assertEqual(startup_documents.doc_refusal_message(refusal), message)
        self.assertTrue((m2 / "2nd" / "m.tex").is_file())  # the '::' cases above fail on their rule, not a missing file

    def test_rejects_a_dot_named_path(self):
        """A path or a '::' build root with a dot-named part below --manuscript, symlinks resolved, is refused naming
        that part (DocDotNamed): nothing there is the manuscript, so the document could never be shown."""
        ms = self.ms.resolve()
        (ms / ".Private").mkdir()
        (ms / ".Private" / "main.tex").write_text(FIXTURE_TEX, encoding="utf-8")
        (ms / "sub" / "rr" / ".draft.tex").write_text(FIXTURE_TEX, encoding="utf-8")
        (ms / "linked").symlink_to(".Private", target_is_directory=True)
        why = "Limn never reads a file under a dot-named part of the manuscript (.git, .env, ...), so it cannot serve this document"
        cases = [
            (
                "pp=논문:.Private/main.tex",
                DocDotNamed("pp", "path", ".Private", ms / ".Private" / "main.tex"),
                "--doc pp: the path has a dot-named part (.Private) - %s: %s" % (why, ms / ".Private" / "main.tex"),
            ),
            (
                "pp=논문:linked/main.tex",
                DocDotNamed("pp", "path", ".Private", ms / ".Private" / "main.tex"),
                "--doc pp: the path has a dot-named part (.Private) - %s: %s" % (why, ms / ".Private" / "main.tex"),
            ),
            (
                "rr=답변서:sub/rr/.draft.tex",
                DocDotNamed("rr", "path", ".draft.tex", ms / "sub" / "rr" / ".draft.tex"),
                "--doc rr: the path has a dot-named part (.draft.tex) - %s: %s"
                % (why, ms / "sub" / "rr" / ".draft.tex"),
            ),
            (
                "pp=논문:.Private::main.tex",
                DocDotNamed("pp", "root", ".Private", ms / ".Private"),
                "--doc pp: the build root has a dot-named part (.Private) - %s: %s" % (why, ms / ".Private"),
            ),
        ]
        for spec, refusal, message in cases:
            with self.subTest(spec):
                got = startup_documents.parse_doc_arg(spec, self.ms)
                self.assertEqual(got, refusal)
                self.assertEqual(startup_documents.doc_refusal_message(refusal), message)

    def test_make_docs_rejects_duplicate_keys_and_marks_main_root(self):
        """make_docs returns the list's own refusals (a repeated key; more than DOCS_MAX values, counted before any is
        parsed) and passes a value's refusal on unchanged; a LaTeX document keyed main sits at the state-folder root."""
        self.assertEqual(
            startup_documents.make_docs(["rr=a:sub/rr/rr.tex", "rr=b:sub/rr/rr.tex"], self.ms, self.paths),
            DocKeyRepeated("rr"),
        )
        self.assertEqual(startup_documents.doc_refusal_message(DocKeyRepeated("rr")), "--doc key is given twice: rr")
        self.assertEqual(
            startup_documents.make_docs(["rr=a:sub/rr/rr.tex", "RR=b:x.tex"], self.ms, self.paths), DocKeyInvalid("RR")
        )
        docs = startup_documents.make_docs(
            ["main=본문:manuscript/2nd/m.tex", "rr=답변서:sub/rr/rr.tex", "rv=코멘트:sub/review.pdf"],
            self.ms,
            self.paths,
        )
        assert isinstance(docs, list)
        # only the LaTeX document keyed main is placed at the state-folder root
        self.assertEqual([d.root for d in docs], [True, False, False])
        self.assertEqual([d.kind for d in docs], ["tex", "tex", "pdf"])
        too_many = ["d%d=x:missing.tex" % i for i in range(DOCS_MAX + 1)]
        self.assertEqual(startup_documents.make_docs(too_many, self.ms, self.paths), TooManyDocs(DOCS_MAX + 1))
        self.assertEqual(
            startup_documents.doc_refusal_message(TooManyDocs(DOCS_MAX + 1)),
            "--doc allows at most %d documents (got %d); serve the others from another instance"
            % (DOCS_MAX, DOCS_MAX + 1),
        )


class Version(unittest.TestCase):
    """app_version: the package version read from limn/__init__.py beside this module."""

    def test_matches_the_package_version(self):
        """The same string the package declares, never the unknown placeholder in a normal install."""
        import limn

        self.assertEqual(startup.app_version(), limn.__version__)

    def test_a_version_file_changed_after_start_does_not_change_the_answer(self):
        """The answer is the version the process loaded: a copy of this module in a package whose __init__.py says
        0.0.1 answers 0.0.1, and still does after that file is rewritten to 0.0.2 (a checkout pulled under a running
        server, dartworklabs/limn#415); a fresh load - a restart - reads 0.0.2."""
        import importlib.util

        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "limn"
            (pkg / "runtime").mkdir(parents=True)
            shutil.copy(Path(startup.__file__), pkg / "runtime" / "startup.py")
            init = pkg / "__init__.py"
            init.write_text('__version__ = "0.0.1"\n', encoding="utf-8")

            def load():
                spec = importlib.util.spec_from_file_location("startup_copy", pkg / "runtime" / "startup.py")
                assert spec and spec.loader
                module = importlib.util.module_from_spec(spec)
                with mock.patch.dict(sys.modules, {"startup_copy": module}):  # its dataclasses look the module up
                    spec.loader.exec_module(module)
                return module

            running = load()
            self.assertEqual(running.app_version(), "0.0.1")
            init.write_text('__version__ = "0.0.2"\n', encoding="utf-8")
            self.assertEqual(running.app_version(), "0.0.1")
            self.assertEqual(load().app_version(), "0.0.2")


if __name__ == "__main__":
    unittest.main()
