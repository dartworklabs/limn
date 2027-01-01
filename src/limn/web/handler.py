"""The HTTP request handler and server classes: transport, the per-request guard, body reading and route dispatch.

Every request reads its body to completion and passes the Host/Origin check. A managed loopback version proof
can answer only that probe. All other requests are identified and admitted (and, for a
POST, role-checked) before any route runs; a refusal anywhere becomes one response in _run. The routes parse what
they take from the body or query string (limn.web.parse) and answer a refused field at once, then call the application
through `app` (limn.web.app.App), which the composition root binds (server.Handler), with the parsed values; no route
reads a body field or a query parameter itself. Each route sends the answer limn.web.answers gives its outcome; the
handler answers only what is its own - a body it cannot read (framing, size, content type, JSON), a Host or Origin it
does not accept, a path no route serves - and the access checks raise their own refusals. The errors are in
limn.web.errors. Statuses, headers and bodies are the agent contract (docs/handbook/api.md).
"""

from __future__ import annotations

import io
import re
import socket
import threading
import time
import traceback
from collections.abc import Callable
from contextlib import ExitStack, nullcontext, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import BaseServer, TCPServer
from typing import ClassVar, final
from urllib.parse import urlparse

from limn.platform.diagnostics import diagnostics
from limn.platform.effects import Changes, observing_changes, reading
from limn.platform.readiness import Readiness
from limn.runtime.config import AccessOptions
from limn.runtime.startup import APP_NAME, app_version
from limn.security.values import HOME_HEADERS, PIN_ACTION_PATH
from limn.web import answers, csp as page_csp, parse, request_input
from limn.web.answers import accepted
from limn.web.app import Document, Json, Principal, WebApplication
from limn.web.compression import accepts_gzip, gzip_body
from limn.web.errors import HTTPError, InputRejected, error_page_html, page_lang
from limn.web.pace import Pace
from limn.web.reply import FileBody, Reply, etag_matches, json_reply as _json_reply
from limn.web.routes import GetRequest, GetRoute, OtherPostRequest, PathPolicy, PinActionRequest, PostDocRequest

READ_SLOTS = threading.BoundedSemaphore(4)
# The most GET answers held in memory at once in the process: bodies made (or being computed) and not yet sent.
# An answer's whole body is in memory from the route's return until the last byte leaves (a listing of 1,000 pins is
# about 3 MB, /viewer.js about 2 MB; only a PDF stays in its file, reply.FileBody), and a client may take its bytes as
# slowly as Handler.slowest_rate allows. Sending happens outside READ_SLOTS, so without this bound the number of bodies held would
# follow the number of connections, which nothing bounds by default (--max-connections is optional). 32 is eight times
# the computation slots: far above what the viewer's own traffic holds at once (a browser keeps at most six connections
# to one origin, and a send on a healthy connection lasts milliseconds), and it caps the bodies held at 32 however
# many readers stall. A GET that finds all 32 taken waits for one - it is never refused.
ANSWER_SLOTS = threading.BoundedSemaphore(32)
# The bytes of an answer handed to the socket at a time. Each must be taken within Handler.timeout, so a client that
# stops reading is cut off long before the whole answer's time is over.
SEND_BYTES = 1 << 16
MAX_BODY = 1 << 20
_READINESS_HEADER = "X-Limn-Readiness"
INTERNAL_ERROR = "서버 내부 오류"  # the 500 sentence; the contract of its two forms is internal_error_body's


def internal_error_body(principal: Principal | None, error: BaseException) -> Json:
    """The 500 body of an unexpected exception (docs/handbook/api.md §오류 응답), reason `internal` either way.

    An admitted principal whose role may read the exception (Principal.sees_error_detail: owner, editor, agent) gets
    `서버 내부 오류: <exception text>`. A viewer, and a request that failed before it was admitted (principal None:
    an exception while its identity was resolved or admitted), get the fixed `서버 내부 오류` - the closed default,
    since the text can name state paths. Pure: the caller logs the traceback and sends the body."""
    if principal is not None and principal.sees_error_detail():
        return {"error": "%s: %s" % (INTERNAL_ERROR, error), "reason": "internal"}
    return {"error": INTERNAL_ERROR, "reason": "internal"}


class Server(ThreadingHTTPServer):
    """The IPv4 listener: daemon request threads, a burst-sized backlog and no reverse DNS during binding."""

    daemon_threads: bool = True
    readiness: Readiness | None = None
    report_activity: Callable[[], None] | None = None
    request_queue_size: int = 128  # so dozens of concurrent requests don't stall a second at a time on SYN retransmits

    def server_bind(self) -> None:
        """Bind the real socket and retain its address without HTTPServer's blocking reverse lookup.

        The display name is the bound address; request authority still uses the configured Host/Origin guards.
        Propagate binding errors unchanged so startup can report an occupied or unavailable address.
        """
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_port: int = port
        self.server_name: str = str(host)

    def get_request(self) -> tuple[socket.socket, object]:
        """Accept a connection whose answers leave as they are written (TCP_NODELAY).

        An answer is several writes: its headers, then its body in pieces. By default the kernel holds a short write
        until the client acknowledges the one before, and a client that waits for the rest acknowledges 40 ms late."""
        connected = super().get_request()
        connected[0].setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return connected

    def server_close(self) -> None:
        """Invalidate this listener's proof key even if closing the socket fails."""
        try:
            super().server_close()
        finally:
            if self.readiness is not None:
                self.readiness.close()
                self.readiness = None

    def service_actions(self) -> None:
        """Use the accepting loop's existing poll to publish activity even when the listener is idle."""
        if self.report_activity is not None:
            self.report_activity()


class Server6(Server):
    """The same server on an IPv6 --bind address."""

    address_family: int = socket.AF_INET6


@final
class _KeptLines(io.BufferedIOBase):
    """A connection's stream that keeps the lines read through it: the header block as it was sent."""

    def __init__(self, stream: io.BufferedIOBase) -> None:
        """Read from stream, with nothing kept yet."""
        super().__init__()
        self._stream: io.BufferedIOBase = stream
        self.lines: list[bytes] = []

    def readline(self, size: int | None = -1, /) -> bytes:
        """The stream's next line, kept."""
        line = self._stream.readline(size)
        self.lines.append(line)
        return line


class Handler(BaseHTTPRequestHandler):
    """One connection's requests. Unbound: a subclass sets `app` (server.Handler) before it serves anything."""

    protocol_version: str = "HTTP/1.1"
    # The version of a request until its line has been read. The library's own is HTTP/0.9, to which it answers with a bare
    # body: before Python 3.14 also when it refuses a version, so that the client gets no status.
    default_request_version: str = ""
    raw_requestline: bytes = b""
    # If the body arrives shorter than Content-Length and the connection never closes, the read would hang forever. Idle keep-alive connections are also closed after this time, and so is one whose client stops taking its answer (SEND_BYTES).
    timeout: ClassVar[float | None] = 30
    # The slowest client served, in bytes per second: a body or an answer of n bytes has timeout + n / slowest_rate
    # seconds to arrive or to leave, a request's line and headers have timeout (limn.web.pace). At 64 KiB/s a 20 MB PDF
    # has about five and a half minutes.
    slowest_rate: ClassVar[int] = 1 << 16

    connection: socket.socket
    rfile: io.BufferedIOBase
    request_version: str
    path: str = ""  # the request target; still empty in the refusal of a request line that names none
    app: ClassVar[WebApplication]
    close_connection: bool = True  # whether the connection ends with this request; the library decides it per request
    _admitted: Principal | None = (
        None  # this request's principal once _guard admits it; None before (reset per request)
    )
    _raw: bytes = b""  # the body, once _read_raw has it
    # the HTML page's Content-Security-Policy for the response being sent (_send); end_headers uses it once
    _page_policy: str | None = None
    # whether the request may still have body bytes nobody read: _read_raw refused it (reset per request)
    _unread: bool = False
    # whether an answer's headers have been sent for this request (reset per request)
    _answered: bool = False

    def __init__(self, request: socket.socket, client_address: object, server: BaseServer) -> None:
        """Serve the connection to its end, as the base class does, with its client's time limits."""
        self._pace: Pace = Pace(request, self.timeout or 0, self.slowest_rate)
        super().__init__(request, client_address, server)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's parameter name
        """No access log: requests carry identities and pin text, and the server prints what it needs itself."""

    def setup(self) -> None:
        """Open the connection's streams, the input within the client's time limits."""
        super().setup()
        self.rfile.close()
        self.rfile = self._pace.reader()

    def handle_one_request(self) -> None:
        """Wait for the connection's next request and serve it; one that does not come in time ends the connection."""
        self._pace.await_request()
        super().handle_one_request()

    def handle(self) -> None:
        """Serve the connection's requests until it closes. A client that resets the socket between requests or inside
        one's headers ends it silently, as _run ends one reset later."""
        try:
            super().handle()
        except ConnectionError:
            self.close_connection = True

    def parse_request(self) -> bool:
        """Read the request line and headers; False once a request that cannot be read has its 400 page.

        http.server's own parse, plus three refusals. An HTTP/0.9 request (a request line without a version) has no
        headers, so none of the checks here could apply, and its answer would be a bare body without a status; nor is
        a line read that ends with that version. A header block that is not whole (request_input.header_block)
        hides headers from every check: the body's length would go unread and a request a proxy forwarded would look
        local. A target that is no URL (unpaired brackets) names no path to answer for."""
        if str(self.raw_requestline, "iso-8859-1").split()[-1:] == ["HTTP/0.9"]:
            self.raw_requestline = b"HTTP/0.9"  # without a method and a path the parse refuses it, with a whole page
        stream, block = self.rfile, _KeptLines(self.rfile)
        self.rfile = block
        try:
            parsed = super().parse_request()
        finally:
            self.rfile = stream
        if not parsed:
            return False
        if not self.request_version:
            self.send_error(400, "Bad request syntax (no HTTP version)")
            return False
        if not request_input.header_block(b"".join(block.lines)):
            self.send_error(400, "Bad header line")
            return False
        try:
            urlparse(self.path)
        except ValueError:
            self.send_error(400, "Bad request target")
            return False
        return True

    def _send(
        self,
        code: int,
        body: bytes,
        ctype: str,
        cache: str | None = None,
        etag: str | None = None,
        disposition: str | None = None,
        csp: str | None = None,
        compress: bool = False,
        file: FileBody | None = None,
        once: bool = False,
        reason: str | None = None,
    ) -> None:
        """Send one complete response: status, Content-Type/Length, Cache-Control (no-store unless given; page images
        cache privately for 10 minutes - they are manuscript pages, like the PDFs), the ETag when given, nosniff,
        WWW-Authenticate on 401, a refusal's reason as X-Limn-Reason, Connection: close on every error, and the anti-framing pair end_headers adds - with
        csp, an HTML page's own policy (limn.web.csp.page_policy), as its Content-Security-Policy. A 200
        with an ETag that the request's If-None-Match names is sent as 304 Not Modified without a body. The
        Content-Disposition value (a download's) goes out on a success only, never on an error or a 304. With
        compress, a client that takes gzip gets the body packed (limn.web.compression) under Content-Encoding, and
        every form of the answer says Vary: Accept-Encoding; with once it says Vary: *. The body, as packed, goes out SEND_BYTES at a time, and a
        file given in its place is read so too. A client that does not take one within `timeout`, or not all of them
        within `timeout` and the time slowest_rate gives the body's size, is cut off (TimeoutError)."""
        self._page_policy = csp
        if etag is not None and code == 200 and etag_matches(self.headers.get("If-None-Match"), etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache or "no-store")
            if compress:
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        if code >= 400:
            # The connection is closed after an error. The request may not have been read to completion, and
            # if the leftover bytes get read as the next request, they'd bypass --allow and author attribution (request smuggling).
            self.close_connection = True
        packed = compress and accepts_gzip(self.headers.get_all("Accept-Encoding") or ())
        if packed:
            body = gzip_body(body)
        size = len(body) if file is None else len(file)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if packed:
            self.send_header("Content-Encoding", "gzip")
        if compress or once:
            self.send_header("Vary", "*" if once else "Accept-Encoding")
        self.send_header("Content-Length", str(size))
        if cache is None or code >= 400:
            cache = "private, max-age=600" if ctype == "image/png" and code < 400 else "no-store"
        self.send_header("Cache-Control", cache)
        if etag is not None and code < 400:
            self.send_header("ETag", etag)
        if disposition is not None and code < 400:
            self.send_header("Content-Disposition", disposition)
        self.send_header("X-Content-Type-Options", "nosniff")
        if code == 401:
            self.send_header("WWW-Authenticate", 'Bearer realm="limn"')
        if reason is not None:
            self.send_header("X-Limn-Reason", reason)
        if self.close_connection:
            self.send_header("Connection", "close")
        self._pace.begin(size)
        self.end_headers()
        pieces = (
            (memoryview(body)[start : start + SEND_BYTES] for start in range(0, size, SEND_BYTES))
            if file is None
            else file.pieces(SEND_BYTES)
        )
        for piece in pieces:
            with self._pace.step():
                self.wfile.write(piece)

    def end_headers(self) -> None:
        """Close the header block of every response - _send's and the base class's own error pages (a malformed
        request line, an unsupported method) - with X-Frame-Options: DENY and a Content-Security-Policy: the HTML
        page's own (_send's csp, used once) or limn.web.csp.FRAME_ONLY, so no other site can frame the viewer and
        trick a click (clickjacking), and on Limn's pages only same-origin scripts and inline code whose hash the policy
        lists can run, whoever inserts them; the policy narrows an injection, it does not sanitize (docs/adr/0026). A
        path that registered fixed policies (limn.web.routes.PathPolicy: a tree image's) gets its policy and its
        Cross-Origin-Resource-Policy on every response instead - a success, a 304 and every refusal or failure alike."""
        policy, self._page_policy = self._page_policy, None
        fixed = self._path_policy()
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(page_csp.HEADER, fixed.csp if fixed else policy or page_csp.FRAME_ONLY)
        if fixed:
            self.send_header("Cross-Origin-Resource-Policy", fixed.resource_policy)
        self._answered = True
        super().end_headers()

    def _path_policy(self) -> PathPolicy | None:
        """The fixed policies the request's path registered, or None (no path read yet, a target that is no URL, or
        none registered)."""
        try:
            return self.app.policies.get(urlparse(self.path).path)
        except ValueError:
            return None

    def _json(self, obj: object, code: int = 200) -> None:
        """Send obj as a UTF-8 JSON response (non-ASCII kept as is), an error's reason in X-Limn-Reason too."""
        match obj:
            case {"reason": str(told)} if code >= 400:
                reason = told
            case object():
                reason = None
        self._send(*_json_reply(obj, code), reason=reason)

    def _read_raw(self) -> bytes:
        """Reads the request body to completion before any response, on every path (including GET/403/404).

        Responding without reading it first would let the same connection's leftover bytes be interpreted
        as a "local request with no headers" - since tailscale serve reuses the backend connection, a tailnet user could slip through that gap."""
        self._raw = b""
        self._unread = True
        if self.headers.get("Transfer-Encoding") is not None:
            self.close_connection = True
            raise HTTPError(
                400, "Transfer-Encoding 은 받지 않습니다. Content-Length 로 보내세요.", reason="transfer_encoding"
            )
        cls = self.headers.get_all("Content-Length") or []
        if len(cls) > 1:
            self.close_connection = True
            raise HTTPError(400, "Content-Length 가 여러 개입니다.", reason="bad_content_length")
        cl = cls[0].strip() if cls else ""
        if cl == "":
            self._unread = False
            return b""
        if not re.fullmatch(r"[0-9]+", cl):  # isdigit() would also accept latin-1 digits like '²'
            self.close_connection = True
            raise HTTPError(400, "Content-Length 가 음이 아닌 정수가 아닙니다.", reason="bad_content_length")
        digits = cl.lstrip("0") or "0"
        maximum = str(MAX_BODY)
        if len(digits) > len(maximum) or (len(digits) == len(maximum) and digits > maximum):
            self.close_connection = True
            raise HTTPError(413, "요청 본문이 너무 큽니다(1 MiB 이하).", reason="body_too_large")
        n = int(digits)
        self._pace.begin(n)
        raw = self.rfile.read(n) if n else b""
        if len(raw) != n:  # a truncated request - never acted on (including /api/clear)
            self.close_connection = True
            raise HTTPError(
                400, "요청 본문이 Content-Length 보다 짧습니다(연결이 끊겼습니다).", reason="body_truncated"
            )
        self._raw = raw
        self._unread = False
        return raw

    def _discard_body(self) -> None:
        """Take what the client still sends of a refused body, unread by anyone, until it stops or Handler.timeout.

        Closing a socket that holds unread bytes resets it, and a client that sends its whole body before it reads
        would then see a broken connection instead of the refusal it was sent."""
        self._pace.begin(0)
        with suppress(OSError):
            self.connection.shutdown(socket.SHUT_WR)
            while self.rfile.read1(1 << 16):
                pass

    def _check_singleton_headers(self, settings: AccessOptions) -> None:
        """Reject ambiguous security headers before either value can become identity.

        Forwarding lists and content negotiation headers retain their list semantics.
        Configured proxy identities are checked only in their provider mode.
        """
        if len(self.headers.get_all("Authorization") or []) > 1:
            raise HTTPError(401, "Authorization: Bearer 헤더가 올바르지 않습니다.", reason="bad_bearer")
        names = [
            _READINESS_HEADER,
            "Host",
            "Origin",
            "Content-Type",
            "Tailscale-User-Login",
            "Tailscale-User-Name",
            "Tailscale-User-Profile-Pic",
        ]
        if settings.auth == "home":
            names.extend(HOME_HEADERS)
        if settings.auth == "trusted-proxy":
            names.extend([settings.proxy_user_header, settings.proxy_name_header])
            if settings.proxy_email_header:
                names.append(settings.proxy_email_header)
        if any(len(self.headers.get_all(name) or []) > 1 for name in names):
            raise HTTPError(400, "보안 헤더는 한 번만 보내세요.", reason="duplicate_header")

    def _check_origin(self) -> None:
        """Blocks cross-origin requests (CSRF) and DNS rebinding.

        - Host: every request must have a loopback name (':' then a port) or *.ts.net.
          DNS rebinding is a browser reaching 127.0.0.1 via evil.example, which shows up in Host.
        - Origin: if present, must be the origin of the Host the request arrived on - the same loopback name and port
          (SSH -L keeps the browser's Host, so a forwarded port matches), the same *.ts.net host, or a --public-host
          (origin_ok). A browser always attaches Origin to a cross-origin POST.
        - Sec-Fetch-Site: a POST a browser marks as sent from another site, another local port included, is refused
          (fetch_site_ok). curl/agents send neither header, so these checks have no effect on them."""
        # --no-origin-check: an escape hatch for when the observed path differs from expectations
        config = self.app.settings()
        self._check_singleton_headers(config.access)
        if not config.origin_check:
            return
        host = self.headers.get("Host")
        # Checked independent of whether the Tailscale-User-* header is present. That header can also be
        # carried on a same-origin GET from a rebinding page with no preflight, so exempting it via that header would bypass the defense entirely (observed).
        if host is not None and not self.app.guards.host_ok(host):
            raise HTTPError(403, "허용되지 않은 Host 입니다: %s" % self.app.header_text(host)[:100], reason="bad_host")
        origin = self.headers.get("Origin")
        if origin is not None and not self.app.guards.origin_ok(origin, host):
            raise HTTPError(
                403, "다른 출처의 요청은 받지 않습니다: %s" % self.app.header_text(origin)[:100], reason="bad_origin"
            )
        site = self.headers.get("Sec-Fetch-Site")
        if not self.app.guards.fetch_site_ok(self.command, site):
            raise HTTPError(
                403, "다른 출처의 요청은 받지 않습니다: %s" % self.app.header_text(site)[:100], reason="bad_origin"
            )

    def _accept_readiness(self, proof: str) -> bool:
        """Verify exactly the updater's direct request, never a forwarded or mixed-credential request."""
        match self.server:
            case Server(readiness=Readiness() as verifier, server_port=port):
                # BaseHTTPRequestHandler normalizes leading double slashes in self.path.
                return (
                    self.requestline == "GET /api/version HTTP/1.1"
                    and self.client_address[0] == "127.0.0.1"
                    and self.connection.getsockname()[0] == "127.0.0.1"
                    and not self.headers.defects
                    and self._direct_headers(proof, port)
                    and verifier.verify(proof)
                )
            case BaseServer():
                return False

    def _direct_headers(self, proof: str, port: int) -> bool:
        """Require the exact authority and allow only the manager's HTTP transport headers, each once."""
        expected = {
            "host": f"127.0.0.1:{port}",
            "accept-encoding": "identity",
            "connection": "close",
            _READINESS_HEADER.lower(): proof,
        }
        for name, value in self.headers.items():
            if expected.pop(name.lower(), None) != value:
                return False
        return "host" not in expected

    def _guard(self) -> Principal | None:
        """Read the body, check Host/Origin and admit who asks. Only a verified version check is nobody's."""
        self._read_raw()
        if len(self.path) > 4096:
            raise HTTPError(414, "경로가 너무 깁니다.", reason="bad_file")
        self._check_origin()
        if (proof := self.headers.get(_READINESS_HEADER)) is not None:
            if not self._accept_readiness(proof):
                raise HTTPError(401, "서버 준비 확인을 인증할 수 없습니다.", reason="unauthenticated")
            return None
        p = self.app.guards.identify(self.headers, self.client_address[0])
        self.app.guards.admit(p, self.headers.get("Host"), self.headers)
        self._admitted = p
        return p

    def _record(self, principal: Principal) -> None:
        """Record a human after a real authorized change (agents never); the local owner retains owner role."""
        self.app.recorder.record(dict(principal.actor), role="owner" if principal.via == "local-owner" else None)

    def _wants_page(self) -> bool:
        """A browser opening the viewer itself (GET / for HTML) - it gets a readable page on a refusal, not JSON."""
        return (
            self.command == "GET"
            and urlparse(self.path).path == "/"
            and "text/html" in (self.headers.get("Accept") or "")
        )

    def _refuse(self, e: HTTPError) -> None:
        """Send a refusal: the readable HTML page to a browser opening / (in page_lang's language, with the run's
        --ui-lang as the default), the JSON error body to everyone else. Both carry the reason in X-Limn-Reason: the
        viewer's service worker reads a refused page or file by its head alone (sw.js refused)."""
        if self._wants_page():
            query = request_input.query_values(urlparse(self.path).query)
            lang = page_lang(
                self.headers, {} if isinstance(query, InputRejected) else query, self.app.settings().ui_lang
            )
            page = error_page_html(e, lang, self.app.messages())
            return self._send(
                e.code,
                page.encode("utf-8"),
                "text/html; charset=utf-8",
                csp=page_csp.page_policy(page),
                reason=e.reason,
            )
        self._json(e.body, e.code)

    def _run(self, fn: Callable[[ExitStack], None]) -> None:
        """Runs one request handler and turns its refusal into the response: HTTPError as is (the answers raise it for
        every refused outcome), a dropped connection silently, anything else as a 500 with the traceback on stderr and
        the body internal_error_body chooses for this request's admitted principal - none until _guard admits one,
        so a failure while identifying gets the fixed sentence, and a keep-alive connection's earlier request never
        lends its principal. A failure after the answer has begun only closes the connection: a second answer would be
        read as the next request's. A browser opening / gets an HTML page instead of JSON. An admitted request's
        activity ends after sending even a refusal or failure, before waiting for the next request."""
        self._admitted = None
        self._unread = False
        self._answered = False
        work = ExitStack()
        try:
            with reading() if self.command in ("GET", "HEAD") else nullcontext():
                fn(work)
        except HTTPError as err:
            self._refuse(err)
            if self._unread:
                self._discard_body()
        except (TimeoutError, BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as e:  # noqa: BLE001 — reports as JSON instead of dropping the connection
            frames = traceback.extract_tb(e.__traceback__)
            cause = repr((type(e).__name__, [(f.filename, f.lineno) for f in frames]))
            diagnostics.emit(cause, traceback.format_exc)
            if self._answered:
                self.close_connection = True
                return
            try:
                self._json(internal_error_body(self._admitted, e), 500)
            except OSError:
                self.close_connection = True
        finally:
            work.close()

    def do_GET(self) -> None:
        """Keep the entire GET read-only, including body reading and admission before computation."""
        with reading():
            self._run(self._get)

    def do_POST(self) -> None:
        """Keep the request active through any recording prompted by a successful POST."""

        def dispatch(work: ExitStack) -> None:
            """Answer the POST, then record a person if a successful route actually changed something - although the
            answer could not be sent."""
            with observing_changes() as changes:
                principal = self._guard()
                if principal is None:
                    return  # A version probe can never reach a document operation.
                answer = self._post(work, changes, principal)
                try:
                    self._json(*answer)
                finally:
                    if changes.changed:
                        self._record(principal)

        self._run(dispatch)

    def _get(self, work: ExitStack) -> None:
        """Read and admit a GET, answer it, then send the answer.

        The request's document is selected first (a key looked up among the run's documents). Two bounds then apply,
        both taken only by a request that passed every check:

        - READ_SLOTS bounds computation. A packaged read (RouteBundle.get_packaged: the viewer's own files) is tried
          without one; any other route is computed inside one, at most that many at a time in the process. The slot
          is given back before the answer is sent: a client that is slow to take its bytes must not hold one while
          others wait to compute.
        - ANSWER_SLOTS bounds the answers held in memory. A request takes one before a route makes its body and
          keeps it until the body is sent, so at most that many bodies exist at once however many readers stall. A
          computed read takes it after its READ_SLOTS slot, so requests queued for computation hold no answer slot
          and cannot keep the viewer's own files waiting.

        A refusal raised by a route is sent after both are released (_run); its body is a short JSON object.
        Version probes and light polls can be retried across a restart. Protect other reads until sent,
        extending the idle window only on the full metadata read used for document visits and edits."""
        principal = self._guard()
        if principal is None:
            self.close_connection = True
            with ExitStack() as held:
                with READ_SLOTS:
                    held.enter_context(ANSWER_SLOTS)
                    reply = _json_reply({"name": APP_NAME, "version": app_version()})
                self._send(*reply)
            return
        u = urlparse(self.path)
        path, q = u.path, accepted(request_input.query_values(u.query))
        self.app.guards.check_read(path, principal)
        metadata = path == "/api/meta"
        if path not in ("/api/version", "/api/update/status") and not (metadata and parse.parse_flag(q, "light")):
            work.enter_context(self.app.activity.request(renew=metadata, login=principal.update_login()))
        # A document-scoped path takes ?doc=<key> (the first document if absent) and is handled for that document (§Multiple documents).
        D = self._request_doc(accepted(parse.parse_doc_choice(q)))
        request = GetRequest(
            path,
            q,
            D,
            principal.actor,
            principal,
            self.headers.get("Host") or "",
            self.headers.get("If-None-Match"),
            time.monotonic_ns(),
        )
        bundle = self.app.routes.bundle
        with ANSWER_SLOTS:
            reply = self._first_answer(bundle.get_packaged, request)
            if reply is not None:
                self._send(*reply)
                return
        with ExitStack() as held:
            with READ_SLOTS:
                held.enter_context(ANSWER_SLOTS)
                reply = self._first_answer(bundle.get, request)
            if reply is None:
                raise HTTPError(404, "없는 경로입니다: %s" % path, reason="not_found")
            if reply.file is not None:
                held.callback(reply.file.close)
            self._send(*reply)

    def _request_doc(self, choice: parse.DocChoice) -> Document:
        """The document a request names (parsed by parse.parse_doc_choice), found by the server: the first document, or
        the one holding the file hint, when neither ?doc= nor the body names one. A new pin's own doc in the body then
        wins over ?doc= when it names another (as it always has). 404 unknown_doc for a key this instance does not
        serve (answers.found_doc)."""
        app = self.app
        doc = answers.found_doc(app.selector.select(choice.key, choice.file_hint), app.header_text)
        if choice.body_key is not None and choice.body_key != doc.key:
            return answers.found_doc(app.selector.select(choice.body_key, None), app.header_text)
        return doc

    @staticmethod
    def _first_answer(routes: tuple[GetRoute, ...], request: GetRequest) -> Reply | None:
        """The answer of the first of routes that serves request, tried in registration order (a /pages/ name with
        no image falls through to the next route), or None when none does. A route's refusal propagates as
        HTTPError. Nothing is sent here."""
        for route in routes:
            reply = route(request)
            if reply is not None:
                return reply
        return None

    def _body(self) -> Json:
        """The request body (already read in full) as a JSON object; {} when empty. 415 bad_content_type unless it is
        application/json (a cross-origin form post needs no preflight), 400 bad_json unless it is a JSON object."""
        raw = self._raw
        if not raw.strip():
            return {}
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            # A cross-origin "simple request" (text/plain form) arrives with no preflight - accepting only JSON closes off that path.
            raise HTTPError(415, "본문은 Content-Type: application/json 으로 보내세요.", reason="bad_content_type")
        return accepted(request_input.json_object(raw))

    def _post(self, work: ExitStack, changes: Changes, principal: Principal) -> tuple[object, int]:
        """The answer to principal's POST, as a JSON value and its status: the role check before counting activity, the
        body/query, scoped authority, then the route (the caller answers and records real changes) - for the request's
        document when the route acts on one. What the route changes is noted in changes; until work ends, a stop of the
        server waits for the answer to it (RequestActivity.answering)."""
        u = urlparse(self.path)
        path = u.path
        self.app.guards.check_role(principal, path)  # the one place roles are enforced, before any state change
        updating = path in ("/api/update/check", "/api/update/apply")
        if updating and u.query:
            accepted(InputRejected("쿼리 문자열이 올바르지 않습니다.", "bad_query"))
        work.enter_context(self.app.activity.request(renew=not updating, login=principal.update_login()))
        work.enter_context(self.app.activity.answering(changes))
        d = self._body()
        q = accepted(request_input.query_values(u.query))
        registered = next((route for route in self.app.routes.bundle.post_documents if route.path == path), None)
        if registered is not None:
            D = self._request_doc(accepted(parse.parse_doc_choice(q, d, new_pin=registered.new_pin)))
            authority = self.app.guards.authorize_post(principal, path, D)
            return registered.action(PostDocRequest(q, d, D, authority, authority.principal))
        return self._post_other(path, d, principal)

    def _post_other(self, path: str, d: Json, principal: Principal) -> tuple[object, int]:
        """Dispatch guarded POSTs by pin action or exact path; anything else is 404."""
        authority = self.app.guards.authorize_post(principal, path)
        m = PIN_ACTION_PATH.fullmatch(path)
        if m:
            action = self.app.routes.bundle.pin_actions.get(m.group(2))
            if action is not None:
                return action(PinActionRequest(int(m.group(1)), authority, d, authority.principal)), 200
        other_post = self.app.routes.bundle.other_posts.get(path)
        if other_post is not None:
            return other_post(OtherPostRequest(authority, d, authority.principal)), 200
        raise HTTPError(404, "없는 경로입니다: %s" % path, reason="not_found")
