"""The managed updater can check one running version without admission to any manuscript."""

import http.client
import json
import os
import socket
import sys
from contextlib import closing

import pytest

from limn import server
from limn.platform.readiness import proof_for
from limn.runtime.activity import RequestActivity
from limn.web.tests.connection_support import assert_transport_closed, running_listener

from helpers import req

_HEADER = "X-Limn-Readiness"


@pytest.fixture
def instance(tmp_path, monkeypatch):
    """Create an isolated manuscript and a named service with an advancing activity clock."""
    runtime = tmp_path.resolve() / "run"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("LIMN_READINESS_INSTANCE", "paper")
    monkeypatch.setenv("NOTIFY_SOCKET", str(runtime / "notify"))
    monkeypatch.setattr(server.startup, "free_port", lambda: 0)
    now = 100
    monkeypatch.setattr(server, "RequestActivity", lambda: RequestActivity(clock=lambda: now))
    paper = tmp_path / "paper"
    paper.mkdir()
    (paper / "private.md").write_text("Private text", encoding="utf-8")

    def start(*options):
        """Bind port zero with normal startup, including the real authority and access guards."""
        nonlocal now
        args = ["--manuscript", str(paper), "--doc", "body=Private:private.md", "--state-dir", str(tmp_path / "state")]
        started = server.start(server.build_arg_parser().parse_args([*args, *options]))
        assert isinstance(started, server.StartedServer)
        now = 200
        return started

    return start, runtime / "limn-readiness" / "paper"


def request(port, proof=None, *, path="/api/version", method="GET", headers=(), host=None, source=None, body=b""):
    """Send the updater's request with optional changes, including repeated and mixed-case headers."""
    with closing(http.client.HTTPConnection("127.0.0.1", port, source_address=source, timeout=3)) as client:
        client.putrequest(method, path, skip_host=True)
        if host != "":
            client.putheader("Host", host or f"127.0.0.1:{port}")
        if proof is not None:
            client.putheader(_HEADER, proof)
        for name, value in headers:
            client.putheader(name, value)
        if body:
            client.putheader("Content-Length", str(len(body)))
        client.endheaders(body)
        with client.getresponse() as response:
            data = response.read()
            if proof:
                assert proof.encode() not in data
            return response.status, json.loads(data)


@pytest.mark.parametrize("options", [[], ["--max-connections", "2"]])
def test_one_probe_returns_only_loaded_version_and_does_not_count_as_activity(instance, options, monkeypatch):
    """Both real listener implementations keep regular authentication, version fields and cleanup."""
    start, key = instance
    started = start("--no-agent-loopback", *options)
    try:
        if options:
            workers = []
            start_worker = started.server._start_worker

            def track_worker(worker):
                """Record the bounded listener's worker before it can send a response."""
                workers.append(worker)
                start_worker(worker)

            monkeypatch.setattr(started.server, "_start_worker", track_worker)

        port = started.server.server_port

        def probe(*args, **kwargs):
            """Wait for the connection slot to be released even if the response arrived first."""
            response = request(port, *args, **kwargs)
            if options:
                worker = workers.pop()
                worker.join(2)
                assert not worker.is_alive(), "Request worker did not retire"
            return response

        with running_listener(started.server) as run:
            proof = proof_for("paper", os.getpid(), port)
            assert probe()[0] == 401
            assert probe("invalid")[0] == 401
            assert probe(proof) == (200, {"name": "limn", "version": server.app_version()})
            assert probe(proof)[0] == 401
            assert probe(path="/api/meta")[0] == 401
            assert started.app.activity.snapshot() == (200, 100, False)
        assert not run.errors
        assert not key.exists()
    finally:
        started.runtime.stop()


def test_reserved_proof_never_admits_a_person_or_accepts_a_forwarded_request(instance):
    """Even a local owner must not receive document authority through a malformed or misdirected probe."""
    start, _ = instance
    started = start("--auth", "local")
    try:
        with running_listener(started.server):
            port = started.server.server_port
            proof = proof_for("paper", os.getpid(), port)
            for change, status in [
                ({"method": "POST"}, 401),
                ({"method": "POST", "path": "/api/clear"}, 401),
                ({"path": "/"}, 401),
                ({"path": "/api/meta"}, 401),
                ({"path": "/api/pins"}, 401),
                ({"path": "//api/version"}, 401),
                ({"path": "/api/version?"}, 401),
                ({"path": "/api/version?doc=body"}, 401),
                ({"body": b"{}"}, 401),
                ({"host": ""}, 401),
                ({"host": "127.0.0.1:1"}, 401),
                ({"host": "evil.example"}, 403),
                ({"headers": [("Origin", "https://evil.example")]}, 403),
                ({"headers": [("Origin", f"http://127.0.0.1:{port}")]}, 401),
                ({"headers": [(_HEADER.lower(), proof)]}, 400),
                ({"headers": [("Host", f"127.0.0.1:{port}")]}, 400),
                ({"headers": [("Forwarded", "for=127.0.0.1")]}, 401),
                ({"headers": [("X-Forwarded-For", "127.0.0.1")]}, 401),
                ({"headers": [("Tailscale-User-Login", "alice@example.com")]}, 401),
                ({"headers": [("Authorization", "Bearer not-a-token")]}, 401),
                ({"headers": [("Cookie", "session=unused")]}, 401),
            ]:
                assert request(port, proof, **change)[0] == status, change.keys()
            if sys.platform == "linux":
                assert request(port, proof, source=("127.0.0.2", 0))[0] == 401
            assert started.app.activity.snapshot() == (200, 100, False)
            assert request(port, proof)[0] == 200
            # The last response byte can arrive before the handler releases its activity slot.
            # Wait for the server to close the connection after the handler returns.
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.sendall(req("GET", "/api/meta", headers={"Host": f"127.0.0.1:{port}", "Connection": "close"}))
                with http.client.HTTPResponse(client) as response:
                    response.begin()
                    assert response.status == 200
                    json.loads(response.read())
                assert_transport_closed(client)
            assert started.app.activity.snapshot() == (200, 200, False)
    finally:
        started.runtime.stop()


@pytest.mark.parametrize("missing", ["NOTIFY_SOCKET", "LIMN_READINESS_INSTANCE", "XDG_RUNTIME_DIR"])
def test_unmanaged_or_unavailable_probe_does_not_break_document_service(instance, monkeypatch, missing):
    """Bad runtime storage disables only managed checks. Neither environment marker alone is sufficient."""
    start, key = instance
    monkeypatch.delenv(missing)
    started = start("--auth", "local")
    try:
        with running_listener(started.server):
            assert not key.exists()
            port = started.server.server_port
            assert request(port, "invalid")[0] == 401
            assert request(port)[0] == 200
            assert request(port, path="/api/meta")[0] == 200
    finally:
        started.runtime.stop()


def test_proxy_identity_keeps_its_ordinary_scope_and_cannot_be_mixed_with_a_probe(instance):
    """An authenticated custom proxy header cannot turn a readiness request into a regular read."""
    start, _ = instance
    started = start("--auth", "trusted-proxy", "--proxy-user-header", "X-Principal")
    try:
        with running_listener(started.server):
            port = started.server.server_port
            identity = [("X-Principal", "alice@example.com")]
            proof = proof_for("paper", os.getpid(), port)
            assert request(port, proof, headers=identity)[0] == 401
            assert request(port, proof, path="/api/meta", headers=identity)[0] == 401
            assert request(port, proof)[0] == 200
            assert request(port, path="/api/meta", headers=identity)[0] == 200
    finally:
        started.runtime.stop()
