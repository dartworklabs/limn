"""Access control (v0.2): identity providers, agent API tokens, member roles, the bind rule, and the v0.1 migration.

Handler tests drive the real request handler over a socketpair (no port is opened), setting the TCP peer
explicitly to tell loopback from non-loopback clients. docs/adr/0002-access-control.md is the design. Every
principal x entry path is test_access_paths.py. At the end, from the v0.2.1 QA: --tailnet-agent through the
composition, `limn member add` refusing logins the server would refuse, and `limn serve` on a busy port.

Run: uv run pytest -q src/limn/security/tests/test_access.py
Opt-in check against a copy of real state (never the live directory — the server writes):
    LIMN_TEST_STATE_COPY=<copy of a state dir> uv run pytest -q src/limn/security/tests/test_access.py -k Migration
"""

import importlib.util
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from limn.pins import retention as trash_rules, runtime as pin_runtime
from limn.pins.context import is_agent
from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.listing import render as md_render
from limn.pins.listing.projection import pin_state
from limn.runtime import startup
from limn.runtime.startup import StartupRefused
from limn.security import access
from limn.security.access import LOCAL_ACTOR, load_tokens
from limn.security.access_store import access_text
from limn.web.answers import CONFIRM_BY_HUMAN

from helpers import extract_js_fn, ps, run_node, set_config
from helpers_access import (
    ALICE,
    BOB,
    CAROL,
    REWRITTEN_CLAUSES,
    TS_HOST,
    AccessBase,
    configure,
    get,
    load_people_file,
    mask,
    member_add,
    member_remove,
    member_set_role,
    reset_access,
    token_create,
    token_revoke,
    without_requester,
)
from helpers_authority import post_authority

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"

# ---------------------------------------------------------------- identity providers


class TailscaleProvider(AccessBase):
    """Loopback identity headers are trusted; remote peers need a valid agent token."""

    def test_headers_trusted_from_loopback(self):
        code, d = self.call("GET", "/api/meta?light=1", headers=ALICE)
        self.assertEqual(code, 200)
        self.assertEqual(
            (d["me"]["login"], d["me"]["name"], d["me"]["role"]), ("alice@example.com", "Alice Kim", "editor")
        )

    def test_headers_ignored_from_non_loopback_peer(self):
        code, d = self.call("GET", "/api/meta?light=1", headers=ALICE, peer="10.0.0.5")
        self.assertEqual(code, 401)
        self.assertIn("error", d)
        self.assertEqual(self.last_headers.get("www-authenticate"), 'Bearer realm="limn"')
        pid = self.add()
        code, _ = self.call("POST", "/api/pins/%d/close" % pid, headers=ALICE, peer="10.0.0.5")
        self.assertEqual(code, 401)
        self.assertFalse(self.pin(pid).get("done"))

    def test_ipv6_and_mapped_loopback_peers_are_loopback(self):
        for peer in ("::1", "::ffff:127.0.0.1"):
            code, d = self.call("GET", "/api/meta?light=1", headers=ALICE, peer=peer)
            self.assertEqual((code, d["me"]["login"]), (200, "alice@example.com"), peer)

    def test_loopback_agent_default_on_and_warned_once(self):
        err = io.StringIO()
        with mock.patch.object(ps.sys, "stderr", err):
            code, d = self.call("GET", "/api/meta?light=1")
            self.call("GET", "/api/pins")
            self.call("GET", "/pins.md")
        self.assertEqual(code, 200)
        self.assertEqual({k: d["me"][k] for k in ("login", "name")}, LOCAL_ACTOR)
        self.assertEqual(d["me"]["role"], "agent")
        self.assertEqual(err.getvalue().count("deprecated"), 1, err.getvalue())
        self.assertIn("limn token create", err.getvalue())

    def test_agent_loopback_off_is_401(self):
        set_config(agent_loopback=False)
        code, d = self.call("GET", "/api/pins")
        self.assertEqual(code, 401)
        self.assertIn("Bearer", d["error"])
        code, _ = self.call("GET", "/api/pins", headers=ALICE)  # people keep working
        self.assertEqual(code, 200)

    def test_agent_logins_from_headers_are_refused(self):
        code, _ = self.call("GET", "/api/meta?light=1", headers={"Tailscale-User-Login": "agent:x"})
        self.assertEqual(code, 401)


class LocalProvider(AccessBase):
    """Local mode attributes loopback requests to the owner and refuses remote peers."""

    def setUp(self):
        super().setUp()
        set_config(auth="local", agent_loopback=False, local_user="alice")

    def test_loopback_is_the_owner_and_tailscale_headers_are_ignored(self):
        code, d = self.call("GET", "/api/meta?light=1", headers=BOB)
        self.assertEqual(code, 200)
        self.assertEqual((d["me"]["login"], d["me"]["name"], d["me"]["role"]), ("alice", "alice", "owner"))

    def test_owner_closes_as_done_and_can_confirm(self):
        """The configured local owner closes directly to done and can approve an agent-created review."""
        pid = self.pin_id()
        code, d = self.call("POST", "/api/pins/%d/close" % pid)
        self.assertEqual((code, d["state"]), (200, "done"))
        rid = self.add(8, 9)
        ps.APP.pin_lifecycle.close_pin(
            rid, post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", rid), CloseRequest()
        )  # an agent's close -> review
        code, d = self.call("POST", "/api/pins/%d/confirm" % rid)
        self.assertEqual((code, d["state"]), (200, "done"))
        self.assertEqual(self.pin(rid)["confirmed_by"]["login"], "alice")

    def test_owner_recorded_as_owner(self):
        """The local owner is recorded by the first real change, never by opening the page."""
        self.call("GET", "/")
        self.assertEqual(self.people_file(), [])
        self.pin_id()
        self.assertEqual([(p["login"], p.get("role")) for p in self.people_file()], [("alice", "owner")])

    def test_non_loopback_is_401_and_agents_use_tokens(self):
        self.assertEqual(self.call("GET", "/api/pins", peer="10.0.0.5")[0], 401)
        _, tok = token_create(ps.APP.C.state, "bot")
        code, d = self.call("GET", "/api/meta?light=1", token=tok)
        self.assertEqual((code, d["me"]["login"], d["me"]["role"]), (200, "agent:bot", "agent"))

    def test_default_owner_login_from_user(self):
        set_config(local_user=None)
        with mock.patch.dict(os.environ, {"USER": "dana"}):
            self.assertEqual(access.local_owner_actor(ps.APP.C.access.local_user)["login"], "dana")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(access.local_owner_actor(ps.APP.C.access.local_user)["login"], "owner")

    def test_an_account_with_an_agents_name_is_the_owner_and_a_person(self):
        """On a machine whose account is called `local` the owner was taken for the agent: their own confirmation of a
        pin was refused as a machine's. An account name that is no UTF-8 made every answer that shows it a 500."""
        set_config(local_user=None)
        for account in ("local", "agent:ci", "\udcff"):
            with self.subTest(account=account), mock.patch.dict(os.environ, {"USER": account}):
                self.assertEqual(self.call("GET", "/api/meta")[1]["me"]["login"], "owner")
                pid = self.pin_id()
                self.call("POST", "/api/pins/%d/close" % pid, {"review": True})
                self.assertEqual(self.call("POST", "/api/pins/%d/confirm" % pid, {})[0], 200)


class TrustedProxyProvider(AccessBase):
    """Only the configured proxy may supply person identity and custom headers."""

    def setUp(self):
        super().setUp()
        set_config(auth="trusted-proxy", agent_loopback=False)
        set_config(trusted_proxies=access.parse_networks("10.0.0.1,192.168.5.0/24"))

    def test_header_trusted_from_configured_proxy(self):
        h = {"X-Forwarded-User": "alice", "X-Forwarded-Preferred-Username": "Alice K"}
        for peer in ("10.0.0.1", "192.168.5.77"):
            code, d = self.call("GET", "/api/meta?light=1", headers=h, peer=peer)
            self.assertEqual(
                (code, d["me"]["login"], d["me"]["name"], d["me"]["role"]), (200, "alice", "Alice K", "editor")
            )

    def test_other_peers_and_missing_header_are_401(self):
        h = {"X-Forwarded-User": "alice"}
        self.assertEqual(self.call("GET", "/api/pins", headers=h, peer="10.0.0.9")[0], 401)
        # loopback is not in the list here
        self.assertEqual(self.call("GET", "/api/pins", headers=h, peer="127.0.0.1")[0], 401)
        self.assertEqual(self.call("GET", "/api/pins", peer="10.0.0.1")[0], 401)  # the proxy, but no user
        # tailscale headers mean nothing
        self.assertEqual(self.call("GET", "/api/pins", headers=ALICE, peer="127.0.0.1")[0], 401)

    def test_custom_header_names_and_email_as_login(self):
        set_config(proxy_user_header="X-Auth-User", proxy_name_header="X-Auth-Name", proxy_email_header="X-Auth-Email")
        h = {
            "X-Auth-User": "u123",
            "X-Auth-Name": "Alice",
            "X-Auth-Email": "alice@example.com",
            "X-Forwarded-User": "mallory",
        }
        code, d = self.call("GET", "/api/meta?light=1", headers=h, peer="10.0.0.1")
        self.assertEqual((code, d["me"]["login"], d["me"]["name"]), (200, "alice@example.com", "Alice"))
        code, d = self.call("GET", "/api/meta?light=1", headers={"X-Auth-User": "u123"}, peer="10.0.0.1")
        self.assertEqual((code, d["me"]["login"]), (200, "u123"))  # no e-mail -> the user header
        self.assertEqual(
            self.call("GET", "/api/pins", headers={"X-Forwarded-User": "mallory"}, peer="10.0.0.1")[0], 401
        )

    def test_proxy_person_pins_and_is_recorded(self):
        """A person the proxy names is a pin's author and is recorded, called by the name before '@' while the proxy
        gives none."""
        h = {"X-Forwarded-User": "alice@example.com"}
        pid = self.pin_id(h, peer="10.0.0.1")
        self.assertEqual(self.pin(pid)["author"], {"login": "alice@example.com", "name": "alice"})
        self.assertEqual([p["login"] for p in self.people_file()], ["alice@example.com"])

    def test_members_only_applies_to_proxy_users(self):
        set_config(members_only=True)
        self.set_people([{"login": "alice@example.com", "name": "Alice"}])
        self.assertEqual(
            self.call("GET", "/api/pins", headers={"X-Forwarded-User": "alice@example.com"}, peer="10.0.0.1")[0], 200
        )
        self.assertEqual(
            self.call("GET", "/api/pins", headers={"X-Forwarded-User": "eve@example.com"}, peer="10.0.0.1")[0], 403
        )

    def test_tokens_work_from_anywhere(self):
        _, tok = token_create(ps.APP.C.state, "ci")
        code, d = self.call("GET", "/api/meta?light=1", token=tok, peer="203.0.113.9")
        self.assertEqual((code, d["me"]["login"]), (200, "agent:ci"))


# ---------------------------------------------------------------- startup rules: bind, loopback agent


class StartupRules(AccessBase):
    """Startup rejects unsafe bind and loopback-agent combinations before serving."""

    def configure(self, *args):
        """Apply the access options of a `limn serve` command line as start() does (limn.runtime.startup.access_options, bound
        into C); a refusal fails the test."""
        a = ps.build_arg_parser().parse_args(["--manuscript", "x", *args])
        opts = startup.access_options(a)
        self.assertNotIsInstance(opts, StartupRefused)
        set_config(access=opts)
        return ps.APP.access_log_lines()

    def refused(self, *args):
        """The message a refused command line gets; main() prints it and exits with status 1."""
        a = ps.build_arg_parser().parse_args(["--manuscript", "x", *args])
        refused = startup.access_options(a)
        self.assertIsInstance(refused, StartupRefused)
        self.assertIsInstance(refused.message, str)  # a message, not a bare exit code
        return refused.message

    def test_defaults_are_v01(self):
        log = self.configure()
        self.assertEqual(
            (ps.APP.C.access.auth, ps.APP.C.access.agent_loopback, ps.APP.C.access.bind, ps.APP.C.access.members_only),
            ("tailscale", True, "127.0.0.1", False),
        )
        self.assertEqual(
            log[0],
            "auth        tailscale · tokens 0 · loopback agent on (deprecated) · tailnet agent off · members-only off",
        )
        self.assertTrue(any(ln.startswith("warning     ") and "deprecated" in ln for ln in log))

    def test_no_agent_loopback(self):
        self.configure("--no-agent-loopback")
        self.assertFalse(ps.APP.C.access.agent_loopback)
        self.assertIn("loopback agent off", self.configure("--no-agent-loopback")[0])

    def test_loopback_agent_forced_off_and_explicit_request_refused(self):
        self.configure("--auth", "trusted-proxy")
        self.assertFalse(ps.APP.C.access.agent_loopback)
        self.configure("--auth", "local")
        self.assertFalse(ps.APP.C.access.agent_loopback)
        self.assertIn("--agent-loopback", self.refused("--auth", "trusted-proxy", "--agent-loopback"))
        self.assertIn("--agent-loopback", self.refused("--auth", "local", "--agent-loopback"))
        self.assertIn(
            "--agent-loopback", self.refused("--bind", "0.0.0.0", "--i-know-this-is-insecure", "--agent-loopback")
        )
        self.configure("--agent-loopback")
        self.assertTrue(ps.APP.C.access.agent_loopback)

    def test_non_loopback_bind_refused_unless_trusted_proxy_or_insecure(self):
        for auth in ("tailscale", "local"):
            msg = self.refused("--auth", auth, "--bind", "0.0.0.0")
            self.assertIn("--i-know-this-is-insecure", msg)
        log = self.configure("--auth", "trusted-proxy", "--bind", "0.0.0.0")
        self.assertTrue(any(ln.startswith("warning     bound to 0.0.0.0") and "trusted-proxy" in ln for ln in log), log)
        self.assertFalse(any("!!!" in ln for ln in log))
        log = self.configure("--bind", "0.0.0.0", "--i-know-this-is-insecure")
        self.assertFalse(ps.APP.C.access.agent_loopback)  # forced off on a non-loopback bind
        self.assertTrue(any("!!!" in ln and "--i-know-this-is-insecure" in ln for ln in log), log)
        self.assertTrue(any(ln.startswith("warning     bound to 0.0.0.0") and "tailscale" in ln for ln in log))

    def test_loopback_binds_are_fine(self):
        for b in ("127.0.0.1", "127.0.0.2", "::1", "localhost"):
            self.configure("--bind", b)
            self.assertTrue(ps.APP.C.access.agent_loopback, b)
        self.refused("--bind", "example.com")

    def test_invalid_values_refused(self):
        self.refused("--trusted-proxies", "proxy.example.com")
        self.refused("--public-host", "https://x.example.com/")
        self.refused("--proxy-user-header", "X User")
        self.refused("--local-user", "agent:me")

    def test_auth_line_counts_tokens_and_members_only(self):
        set_config(state=Path(self.tmp.name) / "state")
        token_create(ps.APP.C.state, "a")
        token_create(ps.APP.C.state, "b")
        log = self.configure("--auth", "local", "--local-user", "alice", "--members-only")
        self.assertEqual(log[0], "auth        local · owner alice · tokens 2 · loopback agent off · members-only on")


# ---------------------------------------------------------------- agent API tokens


class Tokens(AccessBase):
    """Agent tokens retain hashed storage, revocation, and precedence over headers."""

    def test_store_hashes_at_rest_0600_and_lists(self):
        e1, t1 = token_create(ps.APP.C.state)
        e2, t2 = token_create(ps.APP.C.state)
        self.assertEqual((e1["name"], e2["name"]), ("agent", "agent-2"))
        self.assertTrue(t1.startswith("limn_") and len(t1) > 40)
        raw = ps.APP.C.tokens_file.read_text(encoding="utf-8")
        self.assertNotIn(t1, raw)
        self.assertNotIn(t1[len("limn_") :], raw)
        self.assertEqual(stat.S_IMODE(ps.APP.C.tokens_file.stat().st_mode), 0o600)
        d = json.loads(raw)
        self.assertEqual(d["version"], 1)
        self.assertEqual([t["hash"] for t in d["tokens"]], [access.token_hash(t1), access.token_hash(t2)])
        self.assertTrue(
            all(
                re.fullmatch(r"[0-9a-f]{8}", t["id"])
                and re.fullmatch(r"sha256:[0-9a-f]{64}", t["hash"])
                and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", t["created"])
                for t in d["tokens"]
            )
        )
        self.assertEqual([t["name"] for t in load_tokens(ps.APP.C.state)], ["agent", "agent-2"])
        with self.assertRaises(ValueError):
            token_create(ps.APP.C.state, "agent")  # names are unique
        with self.assertRaises(ValueError):
            token_create(ps.APP.C.state, "bad name")
        self.assertEqual(token_revoke(ps.APP.C.state, e1["id"])["name"], "agent")  # by id
        self.assertEqual(token_revoke(ps.APP.C.state, "agent-2")["id"], e2["id"])  # by name
        self.assertIsNone(token_revoke(ps.APP.C.state, "agent-2"))
        self.assertEqual(load_tokens(ps.APP.C.state), [])
        self.assertEqual(stat.S_IMODE(ps.APP.C.tokens_file.stat().st_mode), 0o600)

    def test_token_principal_is_an_agent(self):
        _, tok = token_create(ps.APP.C.state, "ci")
        code, d = self.call("GET", "/api/meta?light=1", token=tok, headers=ALICE)  # a valid token wins over headers
        self.assertEqual(d["me"], {"login": "agent:ci", "name": "ci", "role": "agent"})
        pid = self.pin_id(token=tok)
        self.assertEqual(self.pin(pid)["author"], {"login": "agent:ci", "name": "ci"})
        code, d = self.call("POST", "/api/pins/%d/close" % pid, {"reply": "고침"}, token=tok)
        self.assertEqual((code, d["state"]), (200, "review"))
        code, d = self.call("POST", "/api/pins/%d/confirm" % pid, token=tok)
        self.assertEqual(code, 403)
        self.assertEqual(pin_state(self.pin(pid)), "review")
        self.call("GET", "/", token=tok)
        self.assertEqual(self.people_file(), [])  # never recorded in people.json
        code, d = self.call("GET", "/api/people", token=tok)
        self.assertNotIn("agent:ci", [p["login"] for p in d["people"]])
        self.assertTrue(is_agent({"login": "agent:ci"}) and is_agent(dict(LOCAL_ACTOR)))
        self.assertFalse(is_agent({"login": "alice@example.com"}))

    def test_revoked_token_is_401_without_restart(self):
        e, tok = token_create(ps.APP.C.state, "ci")
        self.assertEqual(self.call("GET", "/api/pins", token=tok)[0], 200)
        token_revoke(ps.APP.C.state, e["id"])
        code, d = self.call("GET", "/api/pins", token=tok)
        self.assertEqual(code, 401)
        self.assertIn("error", d)
        _, tok2 = token_create(ps.APP.C.state, "ci")  # a new token is accepted without restart too
        self.assertEqual(self.call("GET", "/api/pins", token=tok2)[0], 200)

    def test_invalid_token_never_falls_back(self):
        pid = self.add()
        for bad in ("limn_nope", "x"):
            self.assertEqual(self.call("GET", "/api/pins", token=bad)[0], 401)
            self.assertEqual(self.call("POST", "/api/pins/%d/close" % pid, token=bad, headers=ALICE)[0], 401)
        self.assertFalse(self.pin(pid).get("done"))
        self.assertEqual(self.call("GET", "/api/pins", headers={"Authorization": "Bearer "})[0], 401)
        # not ours: ignored
        self.assertEqual(self.call("GET", "/api/pins", headers={"Authorization": "Basic YTpi"})[0], 200)

    def test_token_file_is_reread_when_it_changes(self):
        self.assertEqual(ps.APP.current_tokens(), [])
        _, tok = token_create(ps.APP.C.state, "ci")
        self.assertEqual(access.token_lookup(tok, ps.APP.current_tokens())["name"], "ci")
        ps.APP.C.tokens_file.write_text("{broken", encoding="utf-8")  # unreadable -> no token accepted (fail closed)
        with mock.patch.object(ps.sys, "stderr", io.StringIO()):
            self.assertIsNone(access.token_lookup(tok, ps.APP.current_tokens()))
        with self.assertRaises(ValueError):  # and the CLI refuses to overwrite it
            token_create(ps.APP.C.state, "x")

    def cli(self, *args, env=None):
        e = dict(os.environ, PYTHONPATH=str(SRC))
        e.update(env or {})
        return subprocess.run(
            [sys.executable, "-m", "limn", *args], capture_output=True, text=True, timeout=60, env=e, check=False
        )

    def test_cli_create_list_revoke(self):
        root = Path(self.tmp.name)
        cfg, data = root / "cfg", root / "data"
        cfg.mkdir()
        (cfg / "paper.env").write_text('MANUSCRIPT=%s\nSTATE_DIR="%s"\n' % (self.src, root / "st"), encoding="utf-8")
        (cfg / "other.env").write_text("MANUSCRIPT=%s\n" % self.src, encoding="utf-8")  # no STATE_DIR -> data root
        env = {"LIMN_CONFIG_DIR": str(cfg), "LIMN_DATA_ROOT": str(data)}
        r = self.cli("token", "create", "paper", "--name", "ci", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        tok = r.stdout.strip()
        self.assertTrue(tok.startswith("limn_") and "\n" not in tok)
        self.assertIn("only time", r.stderr)
        tf = root / "st" / "tokens.json"
        self.assertNotIn(tok, tf.read_text(encoding="utf-8"))
        self.assertEqual(stat.S_IMODE(tf.stat().st_mode), 0o600)
        r = self.cli("token", "list", "paper", env=env)
        self.assertIn(" ci ", r.stdout)
        self.assertNotIn(tok, r.stdout)
        self.assertEqual(self.cli("token", "revoke", "paper", "ci", env=env).returncode, 0)
        self.assertEqual(json.loads(tf.read_text(encoding="utf-8"))["tokens"], [])
        self.assertNotEqual(self.cli("token", "revoke", "paper", "ci", env=env).returncode, 0)
        r = self.cli("token", "create", "other", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((data / "other" / "tokens.json").exists())
        r = self.cli("token", "create", "--state-dir", str(root / "plain"), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((root / "plain" / "tokens.json").exists())
        r = self.cli("token", "list", "missing", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no config found", r.stderr)

    def test_cli_env_parsing_matches_instances_sh(self):
        """targets.env_get reads a config line exactly as instances.sh's env_get does (last line wins, whitespace, quotes),
        checked against the shell function itself with whatever bash is first on PATH (3.2 on stock macOS)."""
        from importlib import import_module

        sys.path.insert(0, str(SRC))
        try:
            targets = import_module("limn.administration.targets")
        finally:
            sys.path.remove(str(SRC))
        f = Path(self.tmp.name) / "x.env"
        f.write_text("# STATE_DIR=/no\n  STATE_DIR='/a b'  \r\nOTHER=1\nSTATE_DIR=\"/c\"\n", encoding="utf-8")
        self.assertEqual(targets.env_get(f, "STATE_DIR"), "/c")  # the last line wins
        f.write_text("STATE_DIR='/a b'  \r\n", encoding="utf-8")
        self.assertEqual(targets.env_get(f, "STATE_DIR"), "/a b")
        self.assertIsNone(targets.env_get(f, "NOPE"))
        bash = shutil.which("bash")
        if bash:  # the same answer as instances.sh's env_get
            # eval, not `source <(...)`: bash 3.2 (macOS /bin/bash) sources nothing from a process substitution
            script = 'eval "$(sed -n "/^env_get()/,/^}/p" "$1")"; env_get "$2" STATE_DIR'
            out = subprocess.run(
                [bash, "-c", script, "x", str(SRC / "limn" / "administration/instances.sh"), str(f)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            ).stdout.strip()
            self.assertEqual(out, "/a b")


# ---------------------------------------------------------------- roles and admission


class Roles(AccessBase):
    """Every mutation applies the configured person or agent role boundary."""

    VIEWER_REFUSED = [
        ("/api/pin", {"file": None, "lo": 4, "hi": 5}),
        ("/api/pins/{id}/reply", {"text": "x"}),
        ("/api/pins/{id}/close", None),
        ("/api/pins/{id}/reopen", None),
        ("/api/pins/{id}/edit", {"note": "x", "base_rev": 0}),
        ("/api/pins/{id}/claim", None),
        ("/api/pins/{id}/unclaim", None),
        ("/api/pins/{id}/drop", None),
        ("/api/pins/{id}/restore", None),
        ("/api/pins/{id}/confirm", None),
        ("/api/rebuild?async=1", None),
        ("/api/clear", None),
    ]

    def test_viewer_is_refused_every_state_change(self):
        self.set_people([{"login": "bob@example.com", "name": "Bob", "role": "viewer"}])
        pid = self.add()
        before = ps.APP.C.pins_jsonl.read_bytes()
        for path, body in self.VIEWER_REFUSED:
            if body is not None and "file" in body:
                body = dict(body, file=str(self.main))
            code, d = self.call("POST", path.format(id=pid), body, BOB)
            self.assertEqual(code, 403, (path, d))
        self.assertEqual(ps.APP.C.pins_jsonl.read_bytes(), before)
        self.assertEqual(self.call("GET", "/api/pins", headers=BOB)[0], 200)
        self.assertEqual(self.call("GET", "/pins.md", headers=BOB)[0], 200)
        code, d = self.call("GET", "/api/meta", headers=BOB)
        self.assertEqual((code, d["me"]["role"]), (200, "viewer"))
        code, d = self.call("POST", "/api/pick", {"page": 1, "x0": 0, "y0": 0, "x1": 1, "y1": 1}, BOB)
        self.assertNotEqual(code, 403, d)  # a computation, not a change
        code, d = self.call("POST", "/api/revision-build", {"commit": "0" * 40}, BOB)
        self.assertNotEqual(code, 403, d)

    def test_editor_and_missing_role_can_do_everything(self):
        """Explicit editors and legacy people without a role retain reply, human-close, and confirmation permissions."""
        self.set_people(
            [
                {"login": "alice@example.com", "name": "Alice"},
                {"login": "bob@example.com", "name": "Bob", "role": "editor"},
            ]
        )
        for h in (ALICE, BOB):
            pid = self.pin_id(h)
            self.assertEqual(self.call("POST", "/api/pins/%d/reply" % pid, {"text": "x"}, h)[0], 200)
            self.assertEqual(self.call("POST", "/api/pins/%d/close" % pid, None, h)[1]["state"], "done")
            rid = self.add(8, 9)
            ps.APP.pin_lifecycle.close_pin(
                rid,
                post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", rid),
                CloseRequest(),
            )
            self.assertEqual(self.call("POST", "/api/pins/%d/confirm" % rid, None, h)[1]["state"], "done")

    def test_owner_person_can_confirm(self):
        """An owner arriving as a verified person may confirm an agent-closed review pin."""
        self.set_people([{"login": "alice@example.com", "name": "Alice", "role": "owner"}])
        rid = self.add()
        ps.APP.pin_lifecycle.close_pin(
            rid, post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", rid), CloseRequest()
        )
        self.assertEqual(self.call("POST", "/api/pins/%d/confirm" % rid, None, ALICE)[1]["state"], "done")

    def test_agent_role_person_closes_into_review_and_cannot_confirm(self):
        self.set_people([{"login": "bob@example.com", "name": "Bob", "role": "agent"}])
        pid = self.pin_id(BOB)
        code, d = self.call("POST", "/api/pins/%d/close" % pid, None, BOB)
        self.assertEqual((code, d["state"]), (200, "review"))
        code, _ = self.call("POST", "/api/pins/%d/confirm" % pid, None, BOB)
        self.assertEqual(code, 403)
        code, d = self.call("POST", "/api/pins/%d/reopen" % pid, None, BOB)
        self.assertEqual(code, 200)
        code, d = self.call("POST", "/api/pins/%d/close" % pid, {"review": False}, BOB)  # an explicit body still wins
        self.assertEqual(d["state"], "done")

    def test_loopback_agent_confirm_is_403(self):
        """Loopback agent identity cannot approve its own work and receives the human-confirmation refusal."""
        rid = self.add()
        ps.APP.pin_lifecycle.close_pin(
            rid, post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", rid), CloseRequest()
        )
        code, d = self.call("POST", "/api/pins/%d/confirm" % rid)
        self.assertEqual(code, 403)
        self.assertEqual(d["error"], CONFIRM_BY_HUMAN)

    def test_role_changes_apply_without_restart(self):
        self.call("GET", "/", headers=BOB)  # auto-added, no role
        pid = self.add()
        self.assertEqual(self.call("POST", "/api/pins/%d/reply" % pid, {"text": "a"}, BOB)[0], 200)
        member_set_role(ps.APP.C.state, "bob@example.com", "viewer")
        self.assertEqual(self.call("POST", "/api/pins/%d/reply" % pid, {"text": "b"}, BOB)[0], 403)
        member_set_role(ps.APP.C.state, "bob@example.com", "editor")
        self.assertEqual(self.call("POST", "/api/pins/%d/reply" % pid, {"text": "c"}, BOB)[0], 200)

    def test_unknown_role_value_is_viewer(self):
        self.set_people([{"login": "bob@example.com", "name": "Bob", "role": "admin"}])
        self.assertEqual(ps.APP.role_of("bob@example.com"), "viewer")
        self.assertEqual(self.call("POST", "/api/pin", {"file": str(self.main), "lo": 4, "hi": 4}, BOB)[0], 403)

    def test_record_person_preserves_role(self):
        self.set_people(
            [
                {
                    "login": "bob@example.com",
                    "name": "Bob",
                    "role": "viewer",
                    "first_seen": "2026-09-01 10:00:00",
                    "last_seen": "2026-09-01 10:00:00",
                }
            ]
        )
        self.assertTrue(ps.APP.people_directory.record({"login": "bob@example.com", "name": "Bob P."}, now=10**9 * 2))
        p = self.people_file()[0]
        self.assertEqual((p["role"], p["name"], p["first_seen"]), ("viewer", "Bob P.", "2026-09-01 10:00:00"))

    def test_people_api_and_meta_carry_roles(self):
        self.set_people(
            [
                {"login": "alice@example.com", "name": "Alice", "role": "owner"},
                {"login": "bob@example.com", "name": "Bob"},
            ]
        )
        code, d = self.call("GET", "/api/people", headers=ALICE)
        self.assertEqual(
            {p["login"]: p["role"] for p in d["people"]}, {"alice@example.com": "owner", "bob@example.com": "editor"}
        )
        self.assertEqual(d["me"]["role"], "owner")
        code, d = self.call("GET", "/api/meta", headers=BOB)
        self.assertEqual(d["me"]["role"], "editor")

    def test_member_store_add_list_remove_role(self):
        e = member_add(ps.APP.C.state, "alice@example.com", "viewer")
        self.assertEqual(e, {"login": "alice@example.com", "name": "alice", "role": "viewer"})
        member_add(ps.APP.C.state, "bob@example.com", name="Bob Park")
        with self.assertRaises(ValueError):
            member_add(ps.APP.C.state, "bob@example.com")
        for bad in ("", "local", "agent:x", " a"):
            with self.assertRaises(ValueError):
                member_add(ps.APP.C.state, bad)
        with self.assertRaises(ValueError):
            member_add(ps.APP.C.state, "carol@example.com", "admin")
        self.assertEqual(
            [(p["login"], p["role"]) for p in load_people_file(ps.APP.C.state)],
            [("alice@example.com", "viewer"), ("bob@example.com", "editor")],
        )
        self.assertEqual(member_set_role(ps.APP.C.state, "alice@example.com", "owner")["role"], "owner")
        self.assertIsNone(member_set_role(ps.APP.C.state, "nobody@example.com", "owner"))
        self.assertEqual(member_remove(ps.APP.C.state, "bob@example.com")["login"], "bob@example.com")
        self.assertIsNone(member_remove(ps.APP.C.state, "bob@example.com"))
        d = json.loads(ps.APP.C.people_file.read_text(encoding="utf-8"))
        self.assertEqual(
            d, {"version": 1, "people": [{"login": "alice@example.com", "name": "alice", "role": "owner"}]}
        )
        ps.APP.C.people_file.write_text("{broken", encoding="utf-8")
        with self.assertRaises(ValueError):  # never overwrite a file we could not read
            member_add(ps.APP.C.state, "dan@example.com")
        self.assertEqual(ps.APP.C.people_file.read_text(encoding="utf-8"), "{broken")

    def test_member_cli(self):
        e = dict(os.environ, PYTHONPATH=str(SRC))
        st = str(ps.APP.C.state)

        def cli(*a):
            return subprocess.run(
                [sys.executable, "-m", "limn", "member", *a],
                capture_output=True,
                text=True,
                timeout=60,
                env=e,
                check=False,
            )

        self.assertEqual(cli("add", "--state-dir", st, "alice@example.com", "--role", "viewer").returncode, 0)
        self.assertEqual(cli("add", "--state-dir", st, "bob@example.com", "--name", "Bob Park").returncode, 0)
        self.assertNotEqual(cli("add", "--state-dir", st, "bob@example.com").returncode, 0)
        self.assertNotEqual(cli("add", "--state-dir", st, "x@example.com", "--role", "admin").returncode, 0)
        self.assertEqual(cli("role", "--state-dir", st, "alice@example.com", "editor").returncode, 0)
        self.assertNotEqual(cli("role", "--state-dir", st, "nobody@example.com", "editor").returncode, 0)
        self.assertEqual(cli("remove", "--state-dir", st, "bob@example.com").returncode, 0)
        r = cli("list", "--state-dir", st)
        self.assertRegex(r.stdout, r"alice@example\.com +editor ")
        self.assertNotIn("bob@example.com", r.stdout)
        self.assertEqual(ps.APP.role_of("alice@example.com"), "editor")  # the server sees it at once


class Admission(AccessBase):
    """Member admission policies gate people while preserving agent access."""

    def test_tailscale_default_policy_is_open_with_attribution(self):
        """Owner policy: with no AUTH and no allowlist, anyone on the tailnet may do everything that works in v0.1,
        attributed to their login; a never-seen person is recorded as an editor with no role field written."""
        self.assertEqual(self.call("GET", "/", headers=CAROL)[0], 200)
        pid = self.pin_id(CAROL)
        self.assertEqual(self.pin(pid)["author"], {"login": "carol@example.com", "name": "Carol Lee"})
        self.assertEqual(self.call("POST", "/api/pins/%d/reply" % pid, {"text": "보충"}, CAROL)[0], 200)
        code, d = self.call("POST", "/api/pins/%d/close" % pid, {"reply": "고침"}, CAROL)
        self.assertEqual((code, d["state"]), (200, "done"))  # a person closing is the reviewer
        rid = self.add(8, 9)
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % rid)[1]["state"], "review")  # the agent's close
        code, d = self.call("POST", "/api/pins/%d/confirm" % rid, None, CAROL)
        self.assertEqual((code, d["state"]), (200, "done"))
        self.assertEqual(self.pin(rid)["confirmed_by"]["login"], "carol@example.com")
        people = self.people_file()
        self.assertEqual([p["login"] for p in people], ["carol@example.com"])
        self.assertNotIn("role", people[0])
        self.assertEqual(ps.APP.role_of("carol@example.com"), "editor")

    def test_members_only_admits_listed_people(self):
        set_config(members_only=True)
        self.set_people([{"login": "alice@example.com", "name": "Alice"}])
        self.assertEqual(self.call("GET", "/", headers=ALICE)[0], 200)
        code, d = self.call("GET", "/", headers=CAROL)
        self.assertEqual(code, 403)
        self.assertIn("limn member add", d["error"])
        self.assertEqual(self.call("POST", "/api/pin", {"file": str(self.main), "lo": 4, "hi": 4}, CAROL)[0], 403)
        self.assertEqual([p["login"] for p in self.people_file()], ["alice@example.com"])  # not recorded
        set_config(allow=frozenset({"carol@example.com"}))  # --allow logins are admitted too
        self.assertEqual(self.call("GET", "/", headers=CAROL)[0], 200)
        member_add(ps.APP.C.state, "bob@example.com")  # a new member is admitted on the next request
        self.assertEqual(self.call("GET", "/api/pins", headers=BOB)[0], 200)
        member_remove(ps.APP.C.state, "bob@example.com")
        self.assertEqual(self.call("GET", "/api/pins", headers=BOB)[0], 403)

    def test_members_only_keeps_agents(self):
        set_config(members_only=True)
        self.assertEqual(self.call("GET", "/api/pins")[0], 200)  # loopback agent
        _, tok = token_create(ps.APP.C.state, "ci")
        self.assertEqual(self.call("GET", "/api/pins", token=tok)[0], 200)
        code, _ = self.call("GET", "/api/pins", headers={"Host": "box.tail1234.ts.net"})  # tagged device
        self.assertEqual(code, 403)

    def test_allow_keeps_v01_semantics(self):
        set_config(allow=frozenset({"alice@example.com"}))
        self.set_people([{"login": "bob@example.com", "name": "Bob"}])
        self.assertEqual(self.call("GET", "/api/pins", headers=ALICE)[0], 200)
        code, d = self.call("GET", "/api/pins", headers=BOB)  # in people.json but not in --allow
        self.assertEqual(code, 403)
        self.assertIn("허용되지 않은 계정", d["error"])
        self.assertEqual(self.call("GET", "/api/pins")[0], 200)
        self.assertEqual(self.call("GET", "/api/pins", headers={"Host": "box.tail1234.ts.net"})[0], 403)


class AdmissionFlagBase(AccessBase):
    """A handler-level base that can switch the instance access flag (<state>/access.json) the way the owner would."""

    def set_flag(self, managed):
        """Write access.json with this flag, as the viewer's switch stores it."""
        ps.APP.C.access_file.write_text(
            access_text(managed, "2026-11-22T00:00:00", "alice@example.com"), encoding="utf-8"
        )

    def status(self, headers=None, path="/api/pins", **kw):
        """The status and error reason of a GET."""
        code, d = self.call("GET", path, headers=headers, **kw)
        return code, (d.get("reason") if isinstance(d, dict) else None)


class UnmanagedUnchanged(AdmissionFlagBase):
    """With no access.json, admission judges exactly as before the flag existed. These pin today's answers in each
    configuration, so a later change to the managed branch cannot alter an unmanaged instance."""

    def test_no_list_admits_everyone(self):
        self.assertEqual(self.status(ALICE)[0], 200)
        self.assertEqual(self.status(CAROL)[0], 200)

    def test_allow_only_refuses_outsider(self):
        set_config(allow=frozenset({"alice@example.com"}))
        self.assertEqual(self.status(ALICE)[0], 200)
        self.assertEqual(self.status(BOB), (403, "not_allowed"))

    def test_members_only_admits_member_or_allow(self):
        set_config(members_only=True, allow=frozenset({"alice@example.com"}))
        self.set_people([{"login": "bob@example.com", "name": "Bob"}])
        self.assertEqual(self.status(ALICE)[0], 200)
        self.assertEqual(self.status(BOB)[0], 200)
        self.assertEqual(self.status(CAROL), (403, "not_member"))

    def test_headerless_tailnet_request_is_admitted_as_the_agent_when_no_list_exists(self):
        """--tailnet-agent with no --allow, no --members-only and no access.json: a tagged device is the agent."""
        set_config(tailnet_agent=True)
        self.assertEqual(self.status(headers={"Host": TS_HOST})[0], 200)

    def test_flag_off_judges_like_no_file(self):
        """access.json present but managed:false is the same as none."""
        self.set_flag(False)
        set_config(allow=frozenset({"alice@example.com"}))
        self.assertEqual(self.status(ALICE)[0], 200)
        self.assertEqual(self.status(BOB), (403, "not_allowed"))


class ManagedAdmission(AdmissionFlagBase):
    """While access.json says managed, people.json alone decides who a header-identified person is."""

    def setUp(self):
        super().setUp()
        self.set_flag(True)
        self.set_people([{"login": "bob@example.com", "name": "Bob"}])

    def test_member_is_admitted(self):
        self.assertEqual(self.status(BOB)[0], 200)

    def test_non_member_is_refused(self):
        code, d = self.call("GET", "/api/pins", headers=CAROL)
        self.assertEqual((code, d["reason"]), (403, "not_member"))
        self.assertIn("limn member add", d["error"])

    def test_allow_is_ignored(self):
        set_config(allow=frozenset({"alice@example.com"}))
        self.assertEqual(self.status(ALICE), (403, "not_member"))
        self.assertEqual(self.status(BOB)[0], 200)

    def test_members_only_is_ignored(self):
        set_config(members_only=True, allow=frozenset({"alice@example.com"}))
        self.assertEqual(self.status(ALICE), (403, "not_member"))
        self.assertEqual(self.status(BOB)[0], 200)

    def test_empty_people_admits_nobody(self):
        ps.APP.C.people_file.unlink()
        self.assertEqual(self.status(ALICE), (403, "not_member"))
        self.assertEqual(self.status(CAROL), (403, "not_member"))

    def test_token_and_local_owner_still_admitted(self):
        _, tok = token_create(ps.APP.C.state, "ci")
        self.assertEqual(self.status(token=tok)[0], 200)
        set_config(auth="local", agent_loopback=False, local_user="alice")
        self.assertEqual(self.status()[0], 200)

    def test_unusable_access_refuses_header_people(self):
        ps.APP.C.access_file.write_text("not json", encoding="utf-8")
        self.assertEqual(self.status(BOB), (403, "access_unreadable"))
        _, tok = token_create(ps.APP.C.state, "ci")
        self.assertEqual(self.status(token=tok)[0], 200)

    def test_unusable_access_warns_once_per_breakage(self):
        ps.APP.C.access_file.write_text("not json", encoding="utf-8")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.status(BOB)
            self.status(BOB)
        self.assertEqual(err.getvalue().count("access.json"), 1)
        self.assertIn(str(ps.APP.C.access_file), err.getvalue())
        self.set_flag(True)  # a good read re-arms the warning
        self.assertEqual(self.status(BOB)[0], 200)
        ps.APP.C.access_file.write_text("still not json", encoding="utf-8")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.status(BOB)
        self.assertEqual(err.getvalue().count("access.json"), 1)

    def test_unusable_people_with_managed_refuses(self):
        """The closed state: nobody is a member while people.json cannot be used, and the refusal names that file
        instead of reading as an ordinary "you are not a member"."""
        ps.APP.C.people_file.write_text("not json", encoding="utf-8")
        code, d = self.call("GET", "/api/pins", headers=BOB)
        self.assertEqual((code, d["reason"]), (403, "people_unreadable"))
        self.assertIn("people.json", d["error"])
        _, tok = token_create(ps.APP.C.state, "ci")
        self.assertEqual(self.status(token=tok)[0], 200)

    def test_headerless_tailnet_request_is_refused_when_managed(self):
        """A managed instance has a list (people.json), though neither --allow nor --members-only was given."""
        set_config(tailnet_agent=True)
        self.assertEqual(self.status(headers={"Host": TS_HOST}), (403, "headerless"))

    def test_headerless_tailnet_request_is_refused_when_access_is_unusable(self):
        """If we cannot tell whether a list exists, assume one does."""
        set_config(tailnet_agent=True)
        ps.APP.C.access_file.write_text("not json", encoding="utf-8")
        self.assertEqual(self.status(headers={"Host": TS_HOST}), (403, "headerless"))

    def test_change_applies_without_restart(self):
        self.assertEqual(self.status(CAROL), (403, "not_member"))
        self.set_people([{"login": "carol@example.com", "name": "Carol"}])
        self.assertEqual(self.status(CAROL)[0], 200)
        ps.APP.C.access_file.unlink()  # switched off again: today's judgement
        self.assertEqual(self.status(ALICE)[0], 200)


# ---------------------------------------------------------------- Host/Origin with --public-host


class PublicHost(AccessBase):
    """Configured public hosts control request origins and the advertised base URL."""

    def setUp(self):
        super().setUp()
        set_config(public_hosts=access.parse_public_hosts(["limn.example.com", "alt.example.com:8443"]))

    def test_parse(self):
        self.assertEqual(ps.APP.C.access.public_hosts, (("limn.example.com", None), ("alt.example.com", 8443)))
        self.assertEqual(
            access.parse_public_hosts(["a.example.com,B.example.com:9000", "a.example.com"]),
            (("a.example.com", None), ("b.example.com", 9000)),
        )
        for bad in ("https://x.example.com", "x.example.com/p", "localhost", "a b", "x.example.com:99999"):
            with self.assertRaises(ValueError):
                access.parse_public_hosts([bad])

    def test_host_and_origin_rules(self):
        self.assertTrue(ps.APP.host_ok("limn.example.com"))
        self.assertTrue(ps.APP.host_ok("limn.example.com:443"))
        self.assertTrue(ps.APP.host_ok("alt.example.com:8443"))
        self.assertFalse(ps.APP.host_ok("other.example.com"))
        self.assertTrue(ps.APP.origin_ok("https://limn.example.com", "limn.example.com"))
        self.assertTrue(ps.APP.origin_ok("https://limn.example.com:443", "limn.example.com"))
        self.assertFalse(ps.APP.origin_ok("http://limn.example.com", "limn.example.com"))  # https only
        self.assertFalse(ps.APP.origin_ok("https://limn.example.com:8443", "limn.example.com"))
        self.assertFalse(ps.APP.origin_ok("https://evil.example.com", "limn.example.com"))
        self.assertTrue(ps.APP.origin_ok("https://alt.example.com:8443", "alt.example.com:8443"))
        self.assertFalse(ps.APP.origin_ok("https://alt.example.com", "alt.example.com:8443"))
        self.assertFalse(ps.APP.origin_ok("https://limn.example.com", "127.0.0.1:18999"))  # never on a loopback Host
        self.assertFalse(ps.APP.origin_ok("https://limn.example.com", "box.tail1234.ts.net"))
        reset_access()
        self.assertFalse(ps.APP.host_ok("limn.example.com"))  # nothing without the option

    def test_requests_and_pins_md_base(self):
        # A headerless request under a public host is not the loopback agent (v0.2.1) - a person or a token is needed.
        code, _ = self.call(
            "POST",
            "/api/pin",
            {"file": str(self.main), "lo": 4, "hi": 4},
            dict(ALICE, Host="limn.example.com", Origin="https://limn.example.com"),
        )
        self.assertEqual(code, 200)
        code, _ = self.call(
            "POST",
            "/api/pin",
            {"file": str(self.main), "lo": 4, "hi": 4},
            dict(ALICE, Host="limn.example.com", Origin="https://evil.example.com"),
        )
        self.assertEqual(code, 403)
        _, tok = token_create(ps.APP.C.state, "ci")
        self.assertEqual(ps.APP.remote_base_for("limn.example.com"), "https://limn.example.com")
        self.assertEqual(ps.APP.remote_base_for("alt.example.com:8443"), "https://alt.example.com:8443")
        code, md = self.call("GET", "/pins.md", headers={"Host": "limn.example.com"}, token=tok)
        self.assertEqual(code, 200)
        self.assertIn("https://limn.example.com/api/pins/N/close", md)
        self.assertIn("원격: `curl -s https://limn.example.com/pins.md`", md)


# ---------------------------------------------------------------- the agent contract additions


class ContractAdditions(AccessBase):
    """Agent guidance and viewer bootstrap expose the expected access contract."""

    def test_pins_md_has_exactly_one_token_guidance_line(self):
        self.add()
        md = ps.APP.C.pins_md.read_text(encoding="utf-8")
        lines = md.splitlines()
        self.assertEqual(lines.count(md_render.TOKEN_GUIDANCE), 1)
        i = lines.index(md_render.TOKEN_GUIDANCE)
        self.assertTrue(lines[i - 2].startswith("처리한 핀은 닫는다"))  # after the existing guidance paragraph
        self.assertEqual(lines[i - 1], md_render.claim_guidance("http://127.0.0.1:18999"))  # and the v0.2.1 claim line
        self.assertIn("Authorization: Bearer", md_render.TOKEN_GUIDANCE)
        self.assertIn("limn token create <인스턴스>", md_render.TOKEN_GUIDANCE)
        self.assertIn("폐지 예정", md_render.TOKEN_GUIDANCE)
        for s in ("| # | 쪽 | 위치 | 범위 | 메모 |", "# 수정 요청 핀"):
            self.assertIn(s, md)

    def test_js_is_agent(self):
        js = (
            extract_js_fn("isAgent")
            + ";console.log(JSON.stringify([isAgent({login:'local'}),isAgent({login:'agent:ci'}),"
        )
        js += "isAgent({login:'alice@example.com'}),isAgent(null)]))"
        out = run_node(js)
        if out is None:
            self.skipTest("node is not installed")
        self.assertEqual(json.loads(out), [True, True, False, False])


# ---------------------------------------------------------------- migration from v0.1

V01_PINS = [
    {
        "id": 1,
        "file": "{main}",
        "name": "main.tex",
        "page": 1,
        "lo": 4,
        "hi": 5,
        "note": "로컬에서 남긴 메모",
        "at": "2026-09-20 10:00:00",
        "author": {"login": "local", "name": "로컬/에이전트"},
        "rev": 0,
    },
    {
        "id": 2,
        "file": "{main}",
        "name": "main.tex",
        "page": 1,
        "lo": 8,
        "hi": 9,
        "note": "alice 메모",
        "at": "2026-09-20 10:05:00",
        "author": {"login": "alice@example.com", "name": "Alice Kim"},
        "rev": 0,
    },
    {
        "id": 3,
        "file": "{main}",
        "name": "main.tex",
        "page": 1,
        "lo": 17,
        "hi": 17,
        "note": "끝난 핀",
        "at": "2026-09-20 10:10:00",
        "author": {"login": "alice@example.com", "name": "Alice Kim"},
        "done": True,
        "done_at": "2026-09-21 09:00:00",
        "closed_by": {"login": "alice@example.com", "name": "Alice Kim"},
        "rev": 1,
    },
    {
        "id": 4,
        "file": "{main}",
        "name": "main.tex",
        "page": 1,
        "lo": 19,
        "hi": 19,
        "note": "검토할 핀",
        "at": "2026-09-20 10:15:00",
        "author": {"login": "alice@example.com", "name": "Alice Kim"},
        "done": True,
        "review": True,
        "done_at": "2026-09-21 09:30:00",
        "closed_by": {"login": "local", "name": "로컬/에이전트"},
        "close_reply": "고쳤음",
        "close_ref": "PR #1",
        "rev": 1,
    },
    {
        "id": 5,
        "file": "{main}",
        "name": "main.tex",
        "page": 1,
        "lo": 12,
        "hi": 14,
        "note": "이 표는 왜 필요한가요?",
        "kind_req": "question",
        "at": "2026-09-20 10:20:00",
        "author": {"login": "bob@example.com", "name": "Bob Park"},
        "rev": 0,
    },
]
V01_PEOPLE = [
    {
        "login": "alice@example.com",
        "first_seen": "2026-09-20 09:59:00",
        "name": "Alice Kim",
        "last_seen": "2026-09-21 09:00:00",
    },
    {
        "login": "bob@example.com",
        "first_seen": "2026-09-20 10:19:00",
        "name": "Bob Park",
        "last_seen": "2026-09-20 10:20:00",
    },
]


def v03_close_line(md: str) -> str:
    """The one pins.md line v0.3 changes (docs/adr/0005-pin-scoped-changes.md): the close instruction asks for `changes`
    in the numbering of the commit `ref` names and ref = "PR #N (<hash>)". Everything else is compared byte for byte."""
    return (
        md.replace(
            "처리한 핀은 닫는다 — `curl",
            "처리한 핀은 닫는다 — 닫을 때 `changes` 에 이 핀 때문에 바꾼 줄 범위를, `ref` 에 `PR #번호 (커밋 해시)` 를 적는다: `curl",
        )
        .replace(
            '"ref":"커밋/PR(≤80자)"}\'',
            '"ref":"PR #12 (커밋 해시)","changes":[{"file":"main.tex","lo":12,"hi":14}]}' + "'",
        )
        .replace(
            "(본문 생략 가능, 그러면 옛 방식처럼 사유 없이 닫힘)",
            "(본문 생략 가능, 그러면 옛 방식처럼 사유 없이 닫힘. `changes` 의 줄 번호는 `ref` 의 커밋이 만든 판 기준 — 스쿼시 머지 뒤 닫으면 머지된 main 기준, 경로는 위치 칸 기준. 핀마다 커밋을 나누면 더 좋지만 필수는 아니다)",
        )
    )


# pins.md as v0.1.0 renders the fixture above (header timestamp masked as <갱신>, the manuscript path as {src}).
V01_PINS_MD = """\
# 수정 요청 핀

원고: `{src}`
논문: 원고 · 저장소: (없음)
갱신: <갱신>  ·  열린 핀 3건  ·  검토 대기 1건(맨 아래, 처리하지 않는다)  ·  닫힌 핀 1건(뷰어의 '닫힌 핀'에서 확인)

처리한 핀은 닫는다 — `curl -X POST -H 'Content-Type: application/json' -d '{"reply":"무엇을 고쳤는지(≤500자)","ref":"커밋/PR(≤80자)"}' http://127.0.0.1:18999/api/pins/N/close`(본문 생략 가능, 그러면 옛 방식처럼 사유 없이 닫힘) · 줄 번호는 갱신 시각 기준이니 원문을 다시 읽고 고친다 · '질문' 핀은 원고를 고치지 말고(질문이 수정을 뜻할 때만 고친다) `curl -X POST -H 'Content-Type: application/json' -d '{"text":"답(≤1000자)"}' http://127.0.0.1:18999/api/pins/N/reply` 로 답한 뒤 닫는다 · 에이전트가 닫은 핀은 완료가 아니라 검토 대기로 간다(사람이 뷰어에서 [확인]) — 테일넷 주소로 닫는 에이전트는 요청이 사람 신원을 달고 가므로 본문에 `"review":true` 를 넣는다 · 검토 대기 핀은 다시 처리하지 않는다 · 에이전트는 확인(confirm)하지 않는다 — `/api/pins/N/confirm` 은 사람 신원(테일넷 헤더)이 없으면 403
표시: '#N 범위 안'·'#N과 같은 범위' = N과 한 번에 고치고 둘 다 닫는다 · '#N과 일부 겹침' = 참고만, 각자 처리해도 된다 · '처리 중(이름, 약 N분)' = 다른 에이전트가 잡음, 건너뛴다 · '수정됨' = 저장 뒤 메모·범위가 바뀜 · '위치 잃음' = 위치를 되찾지 못함(네가 방금 고친 곳이면 확인 후 닫아도 된다) · '질문' = 고칠 곳이 아니라 물음이다, 답글(reply)로 답하고 닫는다 · '다시 열림' = 검토에서 되돌아온 핀, 메모 칸의 '다시 연 이유'대로 다시 고친다 · '→ @이름' = 담당이 사람인 핀(담당 없는 옛 핀은 사람에게 물은 질문 핀), 사용자가 따로 시키지 않으면 건너뛴다 · '참고 @이름' = 알림만 간 참고용 태그다, 담당이 아니므로 건너뛰지 않는다 · «…» = 줄 안에서 가리킨 부분의 렌더 글자(검색 힌트, 원문과 다를 수 있음)

| # | 쪽 | 위치 | 범위 | 메모 |
|---|---|---|---|---|
| 1 | 1 | `main.tex L4-L5` |  | [로컬/에이전트] 로컬에서 남긴 메모 |
| 2 | 1 | `main.tex L8-L9` |  | [Alice Kim] alice 메모 |
| 5 · 질문 | 1 | `main.tex L12-L14` |  | [Bob Park] 이 표는 왜 필요한가요? |

## 검토 대기 1건 — 사람이 확인할 차례. 에이전트는 다시 처리하지 않는다(다시 열리면 위 열린 표로 돌아온다)

| # | 위치 | 확인할 사람 | 닫을 때 남긴 답 |
|---|---|---|---|
| 4 | `main.tex L19-L19` | Alice Kim | 고쳤음 (PR #1) |
"""


def load_v01():
    """The server module exactly as released in v0.1.0 (from git), or None when the history is not available (shallow CI clone)."""
    for ref in ("v0.1.0", "946a92d"):
        r = subprocess.run(
            ["git", "show", "%s:src/limn/server.py" % ref], cwd=ROOT, capture_output=True, timeout=30, check=False
        )
        if r.returncode == 0 and b"def pins_md_text" in r.stdout:
            break
    else:
        return None
    d = Path(tempfile.mkdtemp(prefix="limn-v01-"))
    (d / "server_v01.py").write_bytes(r.stdout)
    spec = importlib.util.spec_from_file_location("limn_server_v01", d / "server_v01.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    shutil.rmtree(d, ignore_errors=True)
    return mod


class Migration(AccessBase):
    """A v0.1 instance (no AUTH, no tokens.json, people.json without roles) behaves exactly as before."""

    def write_fixture(self, state: Path) -> None:
        state.mkdir(parents=True, exist_ok=True)
        rows = [json.loads(json.dumps(r).replace("{main}", str(self.main))) for r in V01_PINS]
        (state / "pins.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
        )
        (state / "pins.seq").write_text("5", encoding="utf-8")
        (state / "people.json").write_text(
            json.dumps({"version": 1, "people": V01_PEOPLE}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )

    def setUp(self):
        super().setUp()
        self.write_fixture(ps.APP.C.state)
        configure(ps, self.src, self.main, ps.APP.C.state)

    def test_run_argv_is_unchanged(self):
        root = Path(self.tmp.name)
        cfg = root / "cfg"
        cfg.mkdir()
        (cfg / "paper.env").write_text(
            '# a v0.1 config\nLABEL="Paper V"\nMANUSCRIPT=%s\nMAIN=main.tex\nPORT=19130\nTS_PORT=19030\n'
            "STATE_DIR=%s\nGIT_PULL=1\nEXTRA_ARGS=--no-build\n" % (self.src, ps.APP.C.state),
            encoding="utf-8",
        )
        env = dict(os.environ, PYTHONPATH=str(SRC), LIMN_CONFIG_DIR=str(cfg), LIMN_PRINT_ARGV="1")
        r = subprocess.run(
            [sys.executable, "-m", "limn", "run", "paper"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout.splitlines(),
            [
                sys.executable,
                str(SRC / "limn" / "server.py"),
                "--manuscript",
                str(self.src),
                "--port",
                "19130",
                "--state-dir",
                str(ps.APP.C.state),
                "--main",
                "main.tex",
                "--git-pull",
                "--label",
                "Paper V",
                "--no-build",
            ],
        )

    def test_handler_semantics_unchanged(self):
        code, d = self.call("GET", "/api/meta?light=1")  # headerless loopback = the agent
        self.assertEqual({k: d["me"][k] for k in ("login", "name")}, LOCAL_ACTOR)
        code, d = self.call("POST", "/api/pins/1/close", {"reply": "고침"})
        self.assertEqual((code, d["state"]), (200, "review"))
        self.assertEqual(self.pin(1)["closed_by"], LOCAL_ACTOR)
        self.assertEqual(self.call("POST", "/api/pins/4/confirm")[0], 403)
        pid = self.pin_id(ALICE)  # a tailnet person pins, closes, confirms
        self.assertEqual(self.pin(pid)["author"], {"login": "alice@example.com", "name": "Alice Kim"})
        self.assertEqual(self.call("POST", "/api/pins/2/close", None, ALICE)[1]["state"], "done")
        code, d = self.call("POST", "/api/pins/4/confirm", None, ALICE)
        self.assertEqual((code, d["state"]), (200, "done"))
        self.assertEqual(self.call("GET", "/", headers=CAROL)[0], 200)  # a read-only newcomer is no longer auto-added
        people = {p["login"]: p for p in self.people_file()}
        self.assertEqual(sorted(people), ["alice@example.com", "bob@example.com"])
        self.assertTrue(all("role" not in p for p in people.values()))
        self.assertEqual(people["bob@example.com"], V01_PEOPLE[1])  # untouched
        self.assertFalse(ps.APP.C.tokens_file.exists())

    def test_pins_md_matches_the_v01_rendering(self):
        """A v0.1 state renders the v0.1 pins.md byte for byte, apart from the added lines and the one v0.3 close line."""
        code, md = get(ps, "/pins.md")
        self.assertEqual(code, 200)
        # ADR-0056: one more additive line, and the close clause it rewrote put back (the reply line is removed below)
        lines = without_requester(md).replace(REWRITTEN_CLAUSES[0][1], REWRITTEN_CLAUSES[0][0]).split("\n")
        self.assertEqual(lines.count(md_render.TOKEN_GUIDANCE), 1)
        lines.remove(md_render.TOKEN_GUIDANCE)
        lines.remove(md_render.claim_guidance("http://127.0.0.1:18999"))  # v0.2.1: one more additive line
        lines.remove(md_render.REPLY_GUIDANCE)  # v0.2.2: one more additive line
        self.assertEqual(mask("\n".join(lines)), v03_close_line(V01_PINS_MD.replace("{src}", str(self.src))))

    def test_api_and_pins_md_equal_the_v01_server(self):
        """After independent legacy backfill, saved reads retain the old API and Markdown format."""
        v01 = load_v01()
        if v01 is None:
            self.skipTest("v0.1.0 is not in this clone's history (shallow checkout)")
        old_state = Path(self.tmp.name) / "state-v01"
        self.write_fixture(old_state)
        configure(v01, self.src, self.main, old_state)
        ps.APP.assembly.pins.startup.maintain()
        self.compare_with(v01)

    def compare_with(self, v01, headers=None):
        for path in ("/api/pins", "/api/pins?all=1", "/api/pins/dropped", "/api/pins/4"):
            c_old, b_old = get(v01, path, headers)
            c_new, b_new = get(ps, path, headers)
            self.assertEqual(c_new, c_old, path)
            new, old = json.loads(b_new), json.loads(b_old)
            if path == "/api/pins/dropped":  # v0.2.2: the Trash adds a computed expires_ts
                for r in new["dropped"]:  # and hides entries older than TRASH_DAYS
                    self.assertIsInstance(r.pop("expires_ts", 0), (int, float))
                old["dropped"] = [
                    r for r in old["dropped"] if not trash_rules.expired(r, pin_runtime.TRASH_DAYS, time.time())
                ]
            recs = new["dropped"] if path == "/api/pins/dropped" else [new["pin"]] if path == "/api/pins/4" else new
            for r in recs:  # v0.3.2 (ADR-0006): an additive rel_path on line pins
                rel = r.pop("rel_path", None)
                self.assertTrue(rel is None or r["file"].endswith("/" + rel), (path, r["file"], rel))
            self.assertEqual(new, old, path)
        c_old, md_old = get(v01, "/pins.md", headers)
        c_new, md_new = get(ps, "/pins.md", headers)
        self.assertEqual(c_new, c_old)
        # ADR-0056: one more additive line, and the close clause it rewrote put back (the reply line is removed below)
        lines = without_requester(md_new).replace(REWRITTEN_CLAUSES[0][1], REWRITTEN_CLAUSES[0][0]).split("\n")
        self.assertEqual(lines.count(md_render.TOKEN_GUIDANCE), 1)
        lines.remove(md_render.TOKEN_GUIDANCE)
        claim = [ln for ln in lines if ln.startswith("처리를 시작하는 핀은 먼저 잡는다")]
        self.assertEqual(len(claim), 1)  # v0.2.1: one more additive line
        lines.remove(claim[0])
        lines.remove(md_render.REPLY_GUIDANCE)  # v0.2.2: one more additive line
        self.assertEqual(mask("\n".join(lines)), v03_close_line(mask(md_old)))
        _, p_old = get(v01, "/api/people", headers)
        _, p_new = get(ps, "/api/people", headers)
        p_old, p_new = json.loads(p_old), json.loads(p_new)
        self.assertTrue(all(p.pop("role") == "editor" for p in p_new["people"]))  # the only change: an additive role
        p_new["me"].pop("role")
        self.assertEqual(p_new, p_old)

    def test_real_state_copy(self):
        """Opt-in: LIMN_TEST_STATE_COPY=<copy of a real state dir>. The copy is copied again (twice) so neither server
        writes to it; the v0.1.0 server and this one must serve the same pins, pins.md (+ one line) and people."""
        src_state = os.environ.get("LIMN_TEST_STATE_COPY")
        if not src_state:
            self.skipTest("set LIMN_TEST_STATE_COPY to a copy of a real state dir to run this")
        v01 = load_v01()
        if v01 is None:
            self.skipTest("v0.1.0 is not in this clone's history")
        src_state = Path(src_state)
        keep = (
            "pins.jsonl",
            "pins.seq",
            "pins.dropped.jsonl",
            "people.json",
            "events.jsonl",
            "builds.json",
            "built_at.txt",
            "built_src_mtime.txt",
            "head.txt",
            "pages.cur",
            "pins.md",
        )
        states = []
        for tag in ("old", "new"):
            d = Path(self.tmp.name) / ("copy-" + tag)
            d.mkdir()
            for name in keep:
                if (src_state / name).is_file():
                    shutil.copy2(src_state / name, d / name)
            states.append(d)
        m = (
            re.search(r"^원고: `([^`]+)`", (src_state / "pins.md").read_text(encoding="utf-8"), re.M)
            if (src_state / "pins.md").exists()
            else None
        )
        ms = Path(m.group(1)) if m else self.src
        main = next(iter(sorted(ms.glob("*.tex"))), self.main) if ms.is_dir() else self.main
        configure(v01, ms, main, states[0])
        configure(ps, ms, main, states[1])
        self.assertFalse((states[1] / "tokens.json").exists())
        ps.APP.assembly.pins.startup.maintain()
        self.compare_with(v01)
        people = (
            json.loads((states[1] / "people.json").read_text(encoding="utf-8"))["people"]
            if (states[1] / "people.json").exists()
            else []
        )
        for p in people:  # a real person keeps today's rights
            code, _ = get(ps, "/api/pins", {"Tailscale-User-Login": p["login"]})
            self.assertEqual(code, 200, p["login"])
            self.assertEqual(ps.APP.role_of(p["login"]), access.role_value(p.get("role")))


# ---------------------------------------------------------------- --tailnet-agent, `limn member add` and `limn serve` on a busy port (v0.2.1 QA)


def cli(*args, env=None):
    """Run `python -m limn *args` from this checkout's src/ (env added to the environment) -> the CompletedProcess."""
    e = dict(os.environ, PYTHONPATH=str(SRC))
    e.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", "limn", *args], capture_output=True, text=True, timeout=120, env=e, check=False
    )


class TailnetAgentStartup(AccessBase):
    """The tailnet agent opt-in requires loopback support and is logged at startup."""

    def configure(self, *args):
        """Apply the access options of a `limn serve` command line as start() does and return the startup log lines."""
        set_config(access=startup.access_options(ps.build_arg_parser().parse_args(["--manuscript", "x", *args])))
        return ps.APP.access_log_lines()

    def test_default_off_and_logged(self):
        log = self.configure()
        self.assertFalse(ps.APP.C.access.tailnet_agent)
        self.assertIn("tailnet agent off", log[0])

    def test_opt_in_needs_the_loopback_agent(self):
        log = self.configure("--tailnet-agent")
        self.assertTrue(ps.APP.C.access.tailnet_agent)
        self.assertIn("tailnet agent on (deprecated)", log[0])
        for args in (
            ("--tailnet-agent", "--no-agent-loopback"),
            ("--tailnet-agent", "--auth", "local"),
            ("--tailnet-agent", "--auth", "trusted-proxy"),
        ):
            refused = startup.access_options(ps.build_arg_parser().parse_args(["--manuscript", "x", *args]))
            self.assertIsInstance(refused, StartupRefused)
            self.assertIn("--tailnet-agent", refused.message)

    def test_instances_config_key(self):
        root = Path(self.tmp.name)
        cfg = root / "cfg"
        cfg.mkdir()
        (cfg / "paper.env").write_text(
            "MANUSCRIPT=%s\nMAIN=main.tex\nPORT=19130\nSTATE_DIR=%s\nTAILNET_AGENT=1\n" % (self.src, ps.APP.C.state),
            encoding="utf-8",
        )
        env = dict(os.environ, PYTHONPATH=str(SRC), LIMN_CONFIG_DIR=str(cfg), LIMN_PRINT_ARGV="1")
        r = subprocess.run(
            [sys.executable, "-m", "limn", "run", "paper"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--tailnet-agent", r.stdout.splitlines())
        (cfg / "paper.env").write_text(
            "MANUSCRIPT=%s\nMAIN=main.tex\nPORT=19130\nSTATE_DIR=%s\nTAILNET_AGENT=1\nAGENT_LOOPBACK=0\n"
            % (self.src, ps.APP.C.state),
            encoding="utf-8",
        )
        r = subprocess.run(
            [sys.executable, "-m", "limn", "run", "paper"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            check=False,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("TAILNET_AGENT", r.stderr)


class MemberCli(unittest.TestCase):
    """Member CLI validation and list guidance agree with server identity rules."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state"

    def tearDown(self):
        self.tmp.cleanup()

    def test_member_add_rejects_logins_the_server_would_refuse(self):
        for bad in ("bad login", " alice@example.com", "tab\tlogin", "local", "agent:x", ""):
            r = cli("member", "add", "--state-dir", str(self.state), bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn("invalid login", r.stderr)
            self.assertFalse(access.valid_login(bad), bad)
        r = cli("member", "add", "--state-dir", str(self.state), "alice@example.com")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_member_list_footnote_says_how_roles_get_recorded(self):
        self.state.mkdir(parents=True)
        (self.state / "people.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "people": [{"login": "bob@example.com", "name": "Bob", "last_seen": "2026-09-25 10:00:00"}],
                }
            ),
            encoding="utf-8",
        )
        r = cli("member", "list", "--state-dir", str(self.state))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("recorded on first visit", r.stdout)
        self.assertIn("limn member role", r.stdout)


class ServeBusyPort(unittest.TestCase):
    """A port conflict exits with a short diagnostic instead of a traceback."""

    def test_busy_port_is_a_one_line_error(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ms = Path(tmp.name) / "ms"
        ms.mkdir()
        (ms / "main.tex").write_text("\\documentclass{article}\\begin{document}x\\end{document}\n", encoding="utf-8")
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        self.addCleanup(s.close)
        port = s.getsockname()[1]
        r = cli(
            "serve",
            "--manuscript",
            str(ms),
            "--port",
            str(port),
            "--state-dir",
            str(Path(tmp.name) / "state"),
            "--no-build",
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        err = [ln for ln in r.stderr.splitlines() if ln.strip()]
        self.assertEqual(len(err), 1, r.stderr)
        self.assertIn(str(port), err[0])
        self.assertIn("in use", err[0])


if __name__ == "__main__":
    unittest.main()


class PairLinkRoles(AccessBase):
    """POST /api/pair-link (spec §2 쓰기): owner, editor and agent may switch a pair's link; a viewer may not; the
    authority is bound to the document and to the operation."""

    def setUp(self):
        """ms=en served, Alice an owner, Bob an editor, Carol a viewer."""
        super().setUp()
        from helpers_pairs import serve_pair

        serve_pair(self)
        self.set_people(
            [
                {"login": "alice@example.com", "name": "Alice", "role": "owner"},
                {"login": "bob@example.com", "name": "Bob", "role": "editor"},
                {"login": "carol@example.com", "name": "Carol", "role": "viewer"},
            ]
        )

    def test_owner_editor_and_agent_may_change_the_link(self):
        """Each of them switches it, and the file says the last value."""
        for headers, linked in ((ALICE, False), (BOB, True), (None, False)):
            code, d = self.call("POST", "/api/pair-link", {"doc": "ms", "linked": linked}, headers)
            self.assertEqual((code, d.get("linked")), (200, linked), d)
        self.assertFalse(json.loads(ps.APP.C.pairs_file.read_text())["links"]["ms=en"]["linked"])

    def test_a_viewer_is_refused_with_viewer_only(self):
        """Carol is refused before anything is read or written."""
        code, d = self.call("POST", "/api/pair-link", {"doc": "ms", "linked": False}, CAROL)
        self.assertEqual((code, d["reason"]), (403, "viewer_only"))
        self.assertFalse(ps.APP.C.pairs_file.exists())

    def test_the_authority_is_bound_to_the_document_and_the_operation(self):
        """An authority issued for /api/hold, or for the other document, does not switch the link."""
        from limn.web.errors import HTTPError

        from helpers_authority import post_authority

        commands = ps.APP.assembly.pins.commands
        ms, en = ps.APP.docs[0], ps.APP.docs[1]
        pair = commands.pairs.pair_for("ms")
        scope = commands.pin_context()
        for authority in (
            post_authority(scope.store, {"login": "alice@example.com", "name": "Alice"}, "hold", ms),
            post_authority(scope.store, {"login": "alice@example.com", "name": "Alice"}, "pair-link", en),
        ):
            with self.subTest(operation=authority._operation), self.assertRaises(HTTPError) as refused:
                commands.pairs.set_link(pair, False, authority, ms)
            self.assertEqual(refused.exception.body["reason"], "invalid_authority")
        self.assertFalse(ps.APP.C.pairs_file.exists())
