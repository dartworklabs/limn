"""POST /api/pair-link and pins.md (spec §2, §7, §11), on the real app: the switch rewrites pairs.json and then pins.md
under the pin lock, drawing pins.md with the value it writes; switching on aligns before the lock is taken, so the
same request's pins.md has the places; a pins.md that cannot be replaced leaves the value standing and says so.

Run: uv run pytest -q tests/contracts/test_pair_link.py
"""

import json
import os
import threading
from unittest import mock

from limn.pins import store as pin_store
from limn.security.access import LOCAL_ACTOR

from helpers import Base, add_pin, ps, req, split_resp
from helpers_pairs import serve_pair, write_links

SECTION = "\n## 번역 짝\n"
ON = "번역 짝: 본문(`ms`) → English(`en`) · 연결 켜짐"
OFF = "번역 짝: 본문(`ms`) → English(`en`) · 연결 꺼짐 — 핀이 찍힌 문서만 고친다"


class PairLinkTest(Base):
    """ms=en served, one pin on the first paragraph of kr/main.tex."""

    def setUp(self):
        """The pair and the pin."""
        super().setUp()
        self.kr, self.en = serve_pair(self)
        self.pid = add_pin(
            {"doc": "ms", "file": str(self.kr), "lo": 3, "hi": 3, "page": 1, "note": "n"}, dict(LOCAL_ACTOR)
        ).record["id"]
        self.startup = ps.APP.assembly.pins.startup

    def link(self, linked):
        """POST /api/pair-link for ms as the loopback agent; (status, decoded body)."""
        body = json.dumps({"doc": "ms", "linked": linked}).encode()
        status, _, out = split_resp(
            self.talk(req("POST", "/api/pair-link", body, {"Content-Type": "application/json"}))
        )
        return status, json.loads(out)

    def pins_md(self):
        """pins.md as it is on disk."""
        return ps.APP.C.pins_md.read_text(encoding="utf-8")

    def test_switching_off_rewrites_the_pins_md_line_and_drops_the_places(self):
        """With the places drawn, switching off writes the off line and no section."""
        self.startup.maintain()
        self.assertIn(SECTION, self.pins_md())
        self.assertEqual(self.link(False)[0], 200)
        text = self.pins_md()
        self.assertIn(OFF, text)
        self.assertNotIn(SECTION, text)
        self.assertNotIn("· 번역 짝 |", text)

    def test_switching_on_writes_places_in_the_same_request(self):
        """Off, no alignment is kept; switching on aligns before the lock, so its pins.md places the pin."""
        write_links({"ms=en": {"linked": False}})
        self.startup.maintain()
        self.assertIn(OFF, self.pins_md())
        self.assertEqual(self.link(True)[0], 200)
        text = self.pins_md()
        self.assertIn(ON, text)
        self.assertNotIn("짝 자리: 다시 계산 중", text)
        self.assertIn(SECTION + "\n- #%d · `en` · en/main.tex L3-L3" % self.pid, text)

    def test_a_pins_md_failure_is_500_pins_md_not_written_and_the_value_stands(self):
        """pins.md cannot be replaced: 500 pins_md_not_written, the value is switched, GET /pins.md and /api/docs show
        it, and the next maintenance pass repairs the file on disk."""
        self.startup.maintain()
        real = pin_store.atomic_write

        def refuse_pins_md(path, text, **how):
            """Replace every file but pins.md."""
            if path == ps.APP.C.pins_md:
                raise OSError("disk full")
            return real(path, text, **how)

        with mock.patch.object(pin_store, "atomic_write", side_effect=refuse_pins_md):
            status, answer = self.link(False)
        self.assertEqual((status, answer["reason"]), (500, "pins_md_not_written"))
        self.assertNotIn("disk full", answer["error"])
        self.assertFalse(json.loads(ps.APP.C.pairs_file.read_text())["links"]["ms=en"]["linked"])
        self.assertIn(ON, self.pins_md())
        status, _, served = split_resp(self.talk(req("GET", "/pins.md")))
        self.assertIn(OFF, served.decode("utf-8"))
        status, _, docs = split_resp(self.talk(req("GET", "/api/docs")))
        self.assertFalse(next(d for d in json.loads(docs)["docs"] if d["key"] == "ms")["pair"]["linked"])
        self.startup.maintain()
        self.assertIn(OFF, self.pins_md())

    def test_two_requests_at_once_leave_the_last_value(self):
        """Two switches at once: the file parses and holds one of the two values, and pins.md agrees with it."""
        self.startup.maintain()
        answers = []
        threads = [threading.Thread(target=lambda v=v: answers.append(self.link(v)[0])) for v in (False, True)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(answers), [200, 200])
        stored = (
            json.loads(ps.APP.C.pairs_file.read_text())["links"]["ms=en"]["linked"]
            if ps.APP.C.pairs_file.exists()
            else True
        )
        self.assertIn(ON if stored else OFF, self.pins_md())

    def test_no_alignment_and_no_git_inside_the_pin_lock(self):
        """Switching on after an edit aligns today's files - outside the pin lock - and runs no git under it."""
        from limn.pins.pairing import service as pair_service
        from limn.platform import git as platform_git

        write_links({"ms=en": {"linked": False}})
        stamp = self.en.stat().st_mtime + 2
        self.en.write_text(self.en.read_text(encoding="utf-8").replace("Epsilon too", "Epsilon also"), encoding="utf-8")
        os.utime(self.en, (stamp, stamp))
        held = []

        def lock_held():
            """Whether this thread holds the run's pin lock (another thread cannot take it)."""
            free = []
            probe = threading.Thread(
                target=lambda: free.append(
                    ps.APP.RT.pin_lock.acquire(blocking=False) and not ps.APP.RT.pin_lock.release()
                )
            )
            probe.start()
            probe.join(5)
            return free != [True]

        real_read, real_git = pair_service.read_document, platform_git.run_git

        def read_document(*args, **kwargs):
            """Note whether the pin lock is held, then read."""
            held.append(("read", lock_held()))
            return real_read(*args, **kwargs)

        def run_git(*args, **kwargs):
            """Note whether the pin lock is held, then run git."""
            held.append(("git", lock_held()))
            return real_git(*args, **kwargs)

        with (
            mock.patch.object(pair_service, "read_document", side_effect=read_document),
            mock.patch.object(platform_git, "run_git", side_effect=run_git),
        ):
            self.assertEqual(self.link(True)[0], 200)
        self.assertIn(("read", False), held)
        self.assertNotIn(("read", True), held)
        self.assertNotIn(("git", True), held)
        self.assertIn(SECTION, self.pins_md())
