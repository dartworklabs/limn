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

import threading
import time
from contextlib import ExitStack
from typing import ClassVar
from urllib.parse import urlparse

from limn.platform.effects import Changes, observing_changes, reading
from limn.runtime.startup import APP_NAME, app_version
from limn.security.values import PIN_ACTION_PATH
from limn.web import answers, parse, request_input
from limn.web.answers import accepted
from limn.web.app import Document, Json, Principal, WebApplication
from limn.web.errors import HTTPError, InputRejected
from limn.web.guarded import (
    INTERNAL_ERROR as INTERNAL_ERROR,
    MAX_BODY as MAX_BODY,
    SEND_BYTES as SEND_BYTES,
    Front,
    GuardedHandler,
    Server as Server,
    Server6 as Server6,
    internal_error_body as internal_error_body,
)
from limn.web.reply import Reply, json_reply as _json_reply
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


class Handler(GuardedHandler):
    """One connection's requests. Unbound: a subclass sets `app` (server.Handler) before it serves anything."""

    app: ClassVar[WebApplication]
    close_connection: bool

    def _front(self) -> Front:
        """The run's own checks."""
        return self.app

    def _path_policy(self) -> PathPolicy | None:
        """The fixed policies the request's path registered, or None (no path read yet, a target that is no URL, or
        none registered)."""
        try:
            return self.app.policies.get(urlparse(self.path).path)
        except ValueError:
            return None

    def _record(self, principal: Principal) -> None:
        """Record a human after a real authorized change (agents never); the local owner retains owner role."""
        self.app.recorder.record(dict(principal.actor), role="owner" if principal.via == "local-owner" else None)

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
