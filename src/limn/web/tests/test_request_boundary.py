"""Ambiguous HTTP input is refused before attribution or feature side effects."""

import json
import socket
from types import SimpleNamespace

from hypothesis import given, strategies as st

from limn.web.handler import Handler

from helpers import Base, ps, req, set_config, split_resp
from helpers_access import BOB, member_add


def headers_read(block):
    """The (name, value) pairs a route sees of a GET with this header block and the bytes left for the next request,
    or None when the request is refused before any route."""
    seen = []

    class Reader(Handler):
        """The server's transport with a route that only notes what it was given."""

        app = SimpleNamespace(policies={})

        def do_GET(self):
            """Keep the headers and what follows them; end the connection."""
            seen.append((self.headers.items(), self.rfile.read()))
            self.close_connection = True

    client, server = socket.socketpair()
    with client, server:
        client.sendall(b"GET / HTTP/1.1\r\n" + block)
        client.shutdown(socket.SHUT_WR)
        Reader(server, ("127.0.0.1", 0), None)
        server.shutdown(socket.SHUT_WR)
        if not seen:
            assert client.recv(4096).startswith(b"HTTP/1.1 400 ")
    return seen[0] if seen else None


HEADER_PIECES = ["X: a", "From x", "From: x", "Content-Type: message/rfc822", "a", ":", " ", "\t", "\r", "\n", "\r\n"]
HEADER_PIECES += ["\0", "\x0b", "\x85", "\xa0"]


@given(st.lists(st.sampled_from(HEADER_PIECES), max_size=30).map("".join))
def test_every_header_line_sent_is_seen_or_the_request_is_refused(text):
    """Whatever a header block holds, a route sees each of its lines up to the empty one that ends it - alone or as the
    continuation it is - and nothing of the block is left to run as a request; or no route runs."""
    block = text.encode("latin-1") + b"\r\nX-Last: 1\r\n\r\nrest"
    sent, rest = [], block
    while True:
        line, end, rest = rest.partition(b"\n")
        if line in (b"", b"\r"):
            break
        name, _, value = ("", "", line) if line[:1] in (b" ", b"\t") else line.partition(b":")
        if name or not sent:
            sent.append([name, value + end])
        else:
            sent[-1][1] += value + end
    read = headers_read(block)
    if read is not None:
        seen = [(name.encode("latin-1"), value.encode("latin-1").strip()) for name, value in read[0]]
        assert (seen, read[1]) == ([(name, value.strip()) for name, value in sent], rest)


@given(
    st.lists(
        st.tuples(
            st.text("abcXYZ-_09!#$%&'*+.^`|~", min_size=1, max_size=9),
            st.lists(st.text(st.characters(max_codepoint=255, exclude_characters="\r\n")), min_size=1, max_size=3),
            st.sampled_from(["\r\n", "\n"]),
        ),
        max_size=8,
    ),
    st.sampled_from(
        ["message/rfc822", "message/delivery-status", "multipart/mixed", "multipart/form-data; boundary=x"]
    ),
)
def test_a_well_formed_header_block_is_never_refused(fields, content_type):
    """Any token names a header, any bytes but CR and LF are its value, folded or not, and what the content type says
    of the body does not matter while the headers are read."""
    sent = [("Content-Type", [content_type], "\r\n"), *fields]
    block = "".join("%s: %s%s" % (name, (end + " ").join(parts), end) for name, parts, end in sent) + "\r\n"
    read = headers_read(block.encode("latin-1") + b"rest")
    assert read is not None
    assert ([name for name, _ in read[0]], read[1]) == ([name for name, _, _ in sent], b"rest")


class RequestBoundary(Base):
    """Real socket requests expose parsing failures and leave instance files unchanged."""

    def state_files(self):
        """Snapshot persistent bytes so rejected requests cannot hide attribution writes."""
        return {p.relative_to(ps.APP.C.state): p.read_bytes() for p in ps.APP.C.state.rglob("*") if p.is_file()}

    def assert_rejected(self, raw, reason, status=400):
        """The request and an appended valid write produce one refusal and no writes."""
        before = self.state_files()
        trailing = req(
            "POST",
            "/api/pin",
            json.dumps({"file": str(self.main), "lo": 4, "hi": 5}).encode(),
            {"Content-Type": "application/json"},
        )
        response = self.talk(raw + trailing)
        code, headers, body = split_resp(response)
        self.assertEqual((code, json.loads(body)["reason"]), (status, reason))
        self.assertEqual(headers["connection"], "close")
        self.assertEqual(response.count(b"HTTP/1.1 "), 1)
        self.assertEqual(self.state_files(), before)

    def assert_malformed(self, raw):
        """The request and an appended valid write produce one 400 page of http.server's own and no writes."""
        before = self.state_files()
        response = self.talk(raw + req("POST", "/api/clear", b'{"confirm":true}', {"Content-Type": "application/json"}))
        code, headers, _ = split_resp(response)
        self.assertEqual((code, headers.get("connection")), (400, "close"))
        self.assertEqual(response.count(b"HTTP/1.1 "), 1)
        self.assertEqual(self.state_files(), before)

    def test_a_request_line_without_a_version_is_refused(self):
        """HTTP/0.9 has no headers to check and no status or header to answer with: a 400 page, not a bare body, also
        when the line names that version, whatever headers follow. A line that names none is read with its headers by
        the library, which refuses more of them than it takes with a 431 page before Python 3.14."""
        few = (b"", b"Host: evil.example\r\n", b"Host: localhost\r\nConnection: keep-alive\r\n")
        crowded = b"X-N: a\r\n" * 200
        named = (b"GET /api/version HTTP/0.9", b"POST /api/clear HTTP/0.9", b"GET HTTP/0.9", b"HTTP/0.9")
        twice = (b"GET /api/version HTTP/0.9 HTTP/0.9", b"GET /api/version HTTP/1.1 HTTP/0.9")
        for line in (b"GET /api/version", *named, *twice):
            for headers in few if line.endswith(b"version") else (*few, crowded):
                with self.subTest(line=line, headers=headers[:40]):
                    self.assert_malformed(line + b"\r\n" + headers + b"\r\n")

    def test_a_line_that_is_no_header_refuses_the_request(self):
        """A header line the parser cannot read is dropped or ends the headers it returns, so the rest - the body's
        length, the forwarding header that tells a proxied request from a local one - would be missed: 400 instead."""
        no_name = ("Content-Length : 5", "X Account: a", "no colon", "X-N\xe9: a", "From a proxy", ": 5")
        for line in (*no_name, "X: a\r", "\r", "X: a\rX-N: b", "\rX: a"):
            for route in ("GET /api/pins", "POST /api/clear"):
                with self.subTest(line=line, route=route):
                    head = "%s HTTP/1.1\r\nHost: localhost\r\n%s\r\nX-Forwarded-For: 192.0.2.1\r\n\r\n"
                    self.assert_malformed((head % (route, line)).encode("latin-1"))

    def test_a_first_header_line_that_continues_nothing_refuses_the_request(self):
        """A leading space makes a header line the continuation of the one before it. The first line has none, and the
        parser drops it: a body length or a forwarding header written so would be missed."""
        for line in (" X-Forwarded-For: 192.0.2.1", "\tContent-Length: 5", " "):
            with self.subTest(line=line):
                self.assert_malformed(("POST /api/clear HTTP/1.1\r\n%s\r\nHost: localhost\r\n\r\n" % line).encode())

    def test_headers_cut_off_before_their_end_are_never_acted_on(self):
        """A connection that ends inside the headers sent an unknown rest, like a body cut short: a proxy that went
        away before its forwarding header would otherwise have asked as the local agent."""
        pid = self.add()
        before = self.state_files()
        for head in ("", "Host: localhost\r\n", "Host: localhost\r\nX-Forwarded-For: 192.0.2.1", "Host: localhost"):
            with self.subTest(head=head):
                response = self.talk(("POST /api/pins/%d/drop HTTP/1.1\r\n%s" % (pid, head)).encode())
                self.assertEqual(split_resp(response)[0], 400)
                self.assertEqual(self.state_files(), before)

    def test_a_target_that_is_no_url_is_answered(self):
        """A request target whose brackets do not pair gets the 400 page, or the parser's own refusal when the headers
        are too many - never a connection closed without an answer."""
        page = "Host: localhost\r\nAccept: text/html\r\n"
        for line in ("GET http://[/", "GET http://[::1/api/pins", "POST http://[::1/api/clear"):
            for headers in ("Host: localhost\r\n", page):
                with self.subTest(line=line, headers=headers):
                    self.assert_malformed(("%s HTTP/1.1\r\n%s\r\n" % (line, headers)).encode())
        crowded = "GET http://[/ HTTP/1.1\r\n%s\r\n" % ("X-N: a\r\n" * 200)
        self.assertEqual(split_resp(self.talk(crowded.encode()))[0], 431)

    def test_a_path_and_a_body_are_taken_up_to_their_limit(self):
        """A target of 4,096 characters is answered and one more is 414; a body of 1 MiB is read, and one byte more 413."""
        for length, status in ((4096, 200), (4097, 414)):
            with self.subTest(target=length):
                target = "/api/version?x=".ljust(length, "a")
                self.assertEqual(split_resp(self.talk(req("GET", target)))[0], status)
        for length, refusal in ((1 << 20, (400, "bad_file")), ((1 << 20) + 1, (413, "body_too_large"))):
            with self.subTest(body=length):
                body = b'{"file": 3}'.ljust(length)
                answer = split_resp(self.talk(req("POST", "/api/pin", body, {"Content-Type": "application/json"})))
                self.assertEqual((answer[0], json.loads(answer[2])["reason"]), refusal)

    def test_a_request_the_parser_refuses_gets_that_one_answer(self):
        """A request line of the wrong shape, a version nobody speaks and too many headers get the parser's own page and
        nothing after it: a second answer would be read as the next request's."""
        crowded = "GET /api/pins HTTP/1.1\r\n%s\r\n" % ("X-N: a\r\n" * 200)
        for raw, status in (("GET /api/pins x HTTP/1.1\r\n\r\n", 400), ("GET / HTTP/3.0\r\n\r\n", 505), (crowded, 431)):
            with self.subTest(status=status):
                response = self.talk(raw.encode())
                self.assertEqual(split_resp(response)[0], status)
                self.assertEqual(response.count(b"HTTP/1.1 "), 1)

    def test_json_ambiguity_never_records_a_person(self):
        """Duplicate nested/escaped keys and nonstandard constants do not update people."""
        for body in (
            b'{"note":"a","note":"b"}',
            b'{"x":{"a":1,"\\u0061":2}}',
            b'{"x":NaN}',
            b'{"x":1e999}',
            b'{"x":"\\ud800"}',
        ):
            with self.subTest(body=body):
                self.assert_rejected(
                    req("POST", "/api/pin", body, {**BOB, "Content-Type": "application/json"}), "bad_json"
                )

    def test_every_dispatch_shape_checks_query_before_writes(self):
        """GET, document POST, pin action and other POST share the strict query boundary."""
        for method, path in (
            ("GET", "/api/pins"),
            ("POST", "/api/pin"),
            ("POST", "/api/pins/1/close"),
            ("POST", "/api/clear"),
        ):
            set_config(auth="local", local_user="owner")
            for query in ("doc=a&doc=a", "doc=&doc=a", "doc=a&%64oc=b", "doc=%ff", "doc=%"):
                with self.subTest(method=method, path=path, query=query):
                    self.assert_rejected(req(method, path + "?" + query), "bad_query")

    def test_singleton_security_headers_reject_identical_or_conflicting_values(self):
        """Header case and equal values cannot evade singleton framing/identity checks."""
        values = {
            "Host": "127.0.0.1:18999",
            "Origin": "http://localhost",
            "Content-Type": "application/json",
            "Tailscale-User-Login": "bob@example.com",
            "Tailscale-User-Name": "Bob",
            "Tailscale-User-Profile-Pic": "https://example.com/p.png",
            "Content-Length": "0",
            "Authorization": "Basic YTpi",
        }
        for name, value in values.items():
            for second in (value, "different"):
                with self.subTest(name=name, second=second):
                    head = "GET /api/pins HTTP/1.1\r\n"
                    if name != "Host":
                        head += "Host: localhost\r\n"
                    head += f"{name}: {value}\r\n{name.lower()}: {second}\r\n\r\n"
                    reason = (
                        "bad_content_length"
                        if name == "Content-Length"
                        else "bad_bearer"
                        if name == "Authorization"
                        else "duplicate_header"
                    )
                    self.assert_rejected(head.encode(), reason, 401 if name == "Authorization" else 400)

    def test_an_origin_that_is_no_url_is_a_foreign_origin(self):
        """An Origin whose brackets do not pair or hold no address is refused as bad_origin, never a 500."""
        for origin in ("http://[", "http://[::1", "http://[localhost]", "http://]"):
            with self.subTest(origin=origin):
                self.assert_rejected(req("POST", "/api/clear", headers={"Origin": origin}), "bad_origin", 403)

    def test_configured_proxy_identity_headers_are_singletons(self):
        """Custom trusted-proxy user/name/email names receive the same ambiguity guard."""
        set_config(
            auth="trusted-proxy", proxy_user_header="X-Account", proxy_name_header="X-Name", proxy_email_header="X-Mail"
        )
        for name in ("X-Account", "X-Name", "X-Mail"):
            with self.subTest(name=name):
                raw = f"GET /api/pins HTTP/1.1\r\nHost: localhost\r\n{name}: a\r\n{name}: b\r\n\r\n".encode()
                self.assert_rejected(raw, "duplicate_header")

    def test_viewer_role_refusal_precedes_json_and_query_errors(self):
        """A viewer still gets the existing role refusal before malformed write payloads."""
        member_add(ps.APP.C.state, "bob@example.com", "viewer")
        self.assert_rejected(
            req("POST", "/api/pin?doc=a&doc=b", b"{", {**BOB, "Content-Type": "application/json"}), "viewer_only", 403
        )

    def test_malformed_html_query_still_renders_a_complete_error_page(self):
        """Error localization does not rethrow the invalid query it is reporting."""
        code, headers, body = split_resp(self.talk(req("GET", "/?lang=%ff", headers={"Accept": "text/html"})))
        self.assertEqual(code, 400)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn(b"</html>", body)

    def test_raw_non_ascii_query_bytes_are_rejected_before_writes(self):
        """A URI query must percent-encode Unicode; Latin-1 request decoding cannot bless invalid UTF-8."""
        raw = b"GET /api/pins?unknown=\xff HTTP/1.1\r\nHost: localhost\r\n\r\n"
        self.assert_rejected(raw, "bad_query")

    def test_content_length_with_thousands_of_digits_is_bounded_without_conversion(self):
        """Oversized decimal framing returns 413 rather than a Python integer-conversion failure."""
        raw = b"POST /api/pin HTTP/1.1\r\nHost: localhost\r\nContent-Length: " + b"9" * 5000 + b"\r\n\r\n"
        self.assert_rejected(raw, "body_too_large", 413)

    def test_zero_padded_content_length_preserves_normal_requests(self):
        """Thousands of insignificant zeros remain legal for zero or a small complete body."""
        for number, body in ((b"0", b""), (b"2", b"{}")):
            raw = (
                b"GET /api/pins HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nContent-Length: "
                + b"0" * 5000
                + number
                + b"\r\n\r\n"
                + body
            )
            with self.subTest(number=number):
                code, _, payload = split_resp(self.talk(raw))
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(payload), [])
