"""GET /api/pins for many readers at once: one computation's bytes for those who waited for the same list.

The answer may be shared because it is the same for everyone who may read it. Each thing that tells two requests
apart has its case here: who asks (each role and identity source, and those who may not read at all), which pins are
asked for (?all=, ?doc=), and what was written before the request came (docs/handbook/architecture.md §HTTP 읽기
능력과 유지 실행).

Requests are held at the computation slots (limn.web.handler.READ_SLOTS), so every one of them has arrived before the
first list is computed, whatever the load.

Run: uv run pytest -q src/limn/pins/tests/test_shared_list.py
"""

import contextlib
import json
import threading
from unittest import mock

from limn.web import handler

from helpers import ps, set_config
from helpers_access import A_LOGIN, ALICE, BOB, AccessBase, token_create


class ManyReadersAtOnce(AccessBase):
    """Requests that all arrived before any of them was computed."""

    def setUp(self):
        """Three pins by Alice, one of them closed; self.lists counts the lists computed, by their arguments."""
        super().setUp()
        self.ids = [self.pin_id(ALICE, lo=4 + i, hi=5 + i) for i in range(3)]
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % self.ids[2], {}, ALICE)[0], 200)
        self.lists: list[tuple] = []
        listing = ps.APP.pin_listing
        real = type(listing).list_payload

        def counted(this, allp, doc_key=None):
            """PinListing.list_payload, counted."""
            self.lists.append((allp, doc_key))
            return real(this, allp, doc_key)

        patch = mock.patch.object(type(listing), "list_payload", counted)
        patch.start()
        self.addCleanup(patch.stop)

    def at_once(self, *asked) -> list[tuple[int, object]]:
        """Answer (path, headers, token) requests that wait for a computation slot together: the slots are all taken
        until each of them has either arrived there or been answered without one. (status, body) in order."""
        out: list = [None] * len(asked)
        here = threading.Semaphore(0)
        real = handler.GetRequest

        def arrived(*fields):
            """GetRequest, saying that its request is about to queue for a slot."""
            here.release()
            return real(*fields)

        def ask(i, path, headers, token):
            """One request over its own connection."""
            out[i] = self.call("GET", path, None, headers, token=token)
            here.release()

        threads = [threading.Thread(target=ask, args=(i, *one)) for i, one in enumerate(asked)]
        with contextlib.ExitStack() as slots, mock.patch.object(handler, "GetRequest", arrived):
            for _ in range(4):
                slots.enter_context(handler.READ_SLOTS)
            for thread in threads:
                thread.start()
            for _ in threads:
                self.assertTrue(here.acquire(timeout=30))
        for thread in threads:
            thread.join(30)
        return out

    def test_twelve_viewers_waiting_for_one_list_cost_one_computation(self):
        """Every open viewer asks for the whole list after a change. Twelve that wait together are given one
        computation's list, which is the list a request alone is given."""
        answers = self.at_once(*[("/api/pins?all=1", ALICE, None)] * 12)
        self.assertEqual(self.lists, [(True, None)])
        alone = self.call("GET", "/api/pins?all=1", None, ALICE)
        self.assertEqual(alone[0], 200)
        self.assertEqual(len(alone[1]), 3)
        self.assertEqual(answers, [alone] * 12)

    def test_everyone_who_may_read_is_given_what_they_are_given_alone(self):
        """An owner, the same owner with a browser in another language, a viewer, a token agent and the loopback agent
        wait together. Each is
        answered with the bytes the same request is answered with alone, so nothing in the shared list was made for
        the one whose request computed it."""
        self.set_people(
            [
                {"login": A_LOGIN, "name": "Alice Kim", "role": "owner"},
                {"login": "bob@example.com", "name": "Bob", "role": "viewer"},
            ]
        )
        token = token_create(ps.APP.C.state, "worker")[1]
        english = {**ALICE, "Accept-Language": "en"}
        who = [(ALICE, None), (english, None), (BOB, None), ({}, token), ({}, None)]
        asked = [("/api/pins?all=1", headers, bearer) for headers, bearer in who]
        alone = [self.call("GET", path, None, headers, token=bearer) for path, headers, bearer in asked]
        self.assertEqual([code for code, _ in alone], [200] * 5)
        for turn in range(len(asked)):  # each of them in turn is the first to come
            self.lists.clear()
            with self.subTest(first=turn):
                together = self.at_once(*asked[turn:], *asked[:turn])
                self.assertEqual(together, alone[turn:] + alone[:turn])
                self.assertEqual(len(self.lists), 1)

    def test_someone_who_may_not_read_is_refused_while_the_list_is_shared(self):
        """In a members-only viewer a person who is not listed and a token that was never issued wait beside the
        owner for the same list. Both are refused as they are alone, and nothing of the list is in their answers."""
        self.set_people([{"login": A_LOGIN, "name": "Alice Kim", "role": "owner"}])
        set_config(members_only=True)
        listed, stranger, forged = self.at_once(
            ("/api/pins?all=1", ALICE, None),
            ("/api/pins?all=1", BOB, None),
            ("/api/pins?all=1", {}, "limn_not-a-token"),
        )
        self.assertEqual((listed[0], len(listed[1])), (200, 3))
        self.assertEqual((stranger[0], forged[0]), (403, 401))
        for refused in (stranger, forged):
            self.assertNotIn("file_rel", json.dumps(refused[1]))

    def test_each_list_asked_for_is_its_own_answer(self):
        """The whole list, the open pins and each document's pins, asked for together and twice over: every request is
        given the list it asked for, never the one another request computed for a different question."""
        key = ps.APP.docs[0].key
        paths = ["/api/pins?all=1", "/api/pins", "/api/pins?all=1&doc=" + key, "/api/pins?doc=" + key]
        # The document's own lists hold two pins here and the run's three: only their being told apart shows.
        real = ps.APP.pin_doc_key
        with mock.patch.object(
            ps.APP.assembly.pins.commands,
            "pin_doc_key",
            lambda r: "other" if r.get("id") == self.ids[0] else real(r),
        ):
            answers = self.at_once(*[(path, ALICE, None) for path in paths * 2])
        ids = [[row["id"] for row in body] for _, body in answers]
        one, two, three = self.ids
        self.assertEqual(ids, [[one, two, three], [one, two], [two, three], [two]] * 2)

    def test_a_request_after_a_write_sees_it(self):
        """A person replies and asks for the list: the list holds the reply although another was computed just before."""
        self.call("GET", "/api/pins?all=1", None, ALICE)
        self.assertEqual(self.call("POST", "/api/pins/%d/reply" % self.ids[0], {"text": "seen?"}, ALICE)[0], 200)
        rows = self.call("GET", "/api/pins?all=1", None, ALICE)[1]
        self.assertEqual([m["text"] for m in rows[0]["thread"]], ["seen?"])

    def test_pins_md_is_made_for_each_reader(self):
        """GET /pins.md names its requester, so two people who wait for it together are each named in their own."""
        alice, bob = self.at_once(("/pins.md", ALICE, None), ("/pins.md", BOB, None))
        self.assertIn(A_LOGIN, alice[1])
        self.assertNotIn(A_LOGIN, bob[1].split("요청자:")[1].split("\n")[0])
