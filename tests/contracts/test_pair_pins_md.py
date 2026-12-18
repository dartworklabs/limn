"""Every path that draws pins.md says the same of a translation pair (spec §11): a POST, a refresh after publication,
the clear, startup and GET /pins.md each read the link inside the pin lock and draw from the alignment the run
remembers, so after a manuscript edit they all say the pair's places are being recomputed and place no pin, until a
maintenance pass has aligned today's files."""

import json
import os
import shutil
import subprocess
import threading
import time
import unittest
from unittest import mock

from limn.pins.pairing import service as pair_service
from limn.runtime.documents import Doc, PairDecl
from limn.security.access import LOCAL_ACTOR

from helpers import Base, add_pin, ps, req, set_config, split_resp

HEAD = "\\documentclass{article}\n\\begin{document}\n"
TAIL = "\\end{document}\n"
KR = HEAD + "Gamma $x=1$ \\cite{k1} ref 42.\n\nDelta $y=2$ \\cite{k2}.\n\nEpsilon $w=5$ \\cite{k3}.\n" + TAIL
EN = HEAD + "Gamma words $x=1$ \\cite{k1} 42.\n\nDelta more $y=2$ \\cite{k2}.\n\nEpsilon too $w=5$ \\cite{k3}.\n" + TAIL
PENDING = "짝 자리: 다시 계산 중"
SECTION = "\n## 번역 짝\n"


class PairPinsMdTest(Base):
    """A run serving ms (kr/main.tex) and en (en/main.tex), declared as the pair ms=en."""

    def setUp(self):
        """The two documents and the pair; no pairs.json, so the pair is linked."""
        super().setUp()
        self.kr = self.src / "kr" / "main.tex"
        self.en = self.src / "en" / "main.tex"
        for path, text in ((self.kr, KR), (self.en, EN)):
            path.parent.mkdir()
            path.write_text(text, encoding="utf-8")
        paths = ps.APP.C.paths
        ps.APP.set_docs(
            [
                Doc("ms", "본문", "tex", self.kr.parent, self.kr, paths=paths),
                Doc("en", "English", "tex", self.en.parent, self.en, paths=paths),
            ]
        )
        self.addCleanup(ps.APP.set_docs, None)
        set_config(pairs=(PairDecl("ms", "en"),))
        self.startup = ps.APP.assembly.pins.startup

    def pin(self, lo):
        """Pin kr/main.tex line lo as the local agent (the POST's service, which writes pins.md in transact)."""
        return add_pin(
            {"doc": "ms", "file": str(self.kr), "lo": lo, "hi": lo, "page": 1, "note": "n"}, dict(LOCAL_ACTOR)
        )

    def pins_md(self):
        """pins.md as it is on disk."""
        return ps.APP.C.pins_md.read_text(encoding="utf-8")

    def edit(self):
        """Change kr/main.tex's last paragraph (no pin's line) with a reliably newer timestamp, so the alignment the run
        remembers is about yesterday's files."""
        stamp = self.kr.stat().st_mtime + 2
        self.kr.write_text(self.kr.read_text(encoding="utf-8").replace("\\cite{k3}", "\\cite{k3} x"), encoding="utf-8")
        os.utime(self.kr, (stamp, stamp))

    def assert_pending(self, text, label):
        """text is a pins.md whose pair line says the places are pending and which places no pin."""
        self.assertIn("번역 짝: 본문(`ms`) → English(`en`) · 연결 켜짐 · " + PENDING, text, label)
        self.assertNotIn(SECTION, text, label)

    def assert_placed(self, text, pid):
        """text is a pins.md whose pair line is not pending and which places pin pid."""
        self.assertIn("번역 짝: 본문(`ms`) → English(`en`) · 연결 켜짐", text)
        self.assertNotIn(PENDING, text)
        self.assertIn(SECTION, text)
        self.assertIn("- #%d · " % pid, text)

    def test_every_path_that_writes_pins_md_uses_the_same_rule(self):
        """After an edit and before the next maintenance pass, a POST, refresh_pins_md, startup and the clear each write
        a pending pair line and no pair place; after the pass the places are back."""
        first = self.pin(3).record["id"]
        self.assert_pending(self.pins_md(), "before any pass")
        self.startup.maintain()
        self.assert_placed(self.pins_md(), first)
        self.edit()
        self.pin(5)
        self.assert_pending(self.pins_md(), "a POST")
        ps.APP.C.pins_md.unlink()
        ps.APP.assembly.pins.commands.refresh_pins_md()
        self.assert_pending(self.pins_md(), "refresh after publication")
        ps.APP.C.pins_md.unlink()
        self.startup.render_markdown()
        self.assert_pending(self.pins_md(), "startup")
        self.startup.maintain()
        self.assert_placed(self.pins_md(), first)
        self.edit()
        ps.APP.pin_store().clear()
        self.assert_pending(self.pins_md(), "the clear")

    def test_the_link_is_read_inside_the_pin_lock(self):
        """A link written while a rendering waits for the pin lock is the one that rendering writes."""
        self.pin(3)
        self.startup.maintain()
        self.assertIn("연결 켜짐", self.pins_md())
        done = threading.Event()
        with ps.APP.RT.pin_lock:
            worker = threading.Thread(
                target=lambda: (ps.APP.assembly.pins.commands.refresh_pins_md(), done.set()), daemon=True
            )
            worker.start()
            time.sleep(0.2)  # the rendering is now waiting for the lock this thread holds
            self.assertFalse(done.is_set())
            ps.APP.C.pairs_file.write_text(
                json.dumps({"format": "limn-pairs/1", "links": {"ms=en": {"linked": False}}}) + "\n", encoding="utf-8"
            )
        worker.join(10)
        self.assertTrue(done.is_set())
        text = self.pins_md()
        self.assertIn("번역 짝: 본문(`ms`) → English(`en`) · 연결 꺼짐 — 핀이 찍힌 문서만 고친다", text)
        self.assertNotIn(SECTION, text)

    def test_get_pins_md_follows_the_same_rule(self):
        """GET /pins.md draws as the file does: places after a pass, pending and no place after an edit - and the GET
        neither computes an alignment nor writes."""
        pid = self.pin(3).record["id"]
        self.startup.maintain()
        status, _, body = split_resp(self.talk(req("GET", "/pins.md")))
        self.assertEqual(status, 200, body)
        self.assert_placed(body.decode("utf-8"), pid)
        self.edit()
        on_disk = self.pins_md()
        status, _, body = split_resp(self.talk(req("GET", "/pins.md")))
        self.assertEqual(status, 200, body)
        self.assert_pending(body.decode("utf-8"), "GET /pins.md")
        self.assertEqual(self.pins_md(), on_disk)
        self.assertFalse(ps.APP.C.pairs_file.exists())


@unittest.skipUnless(shutil.which("git"), "git not available")
class PairLagPinsMdTest(PairPinsMdTest):
    """The same pair in a repository, its source moved ahead of the translation in one paragraph: the lag list follows
    the rule of the places - a pins.md drawn after an edit and before the next run says the list is being computed
    again and lists no row of it."""

    def setUp(self):
        """Commit both files, then a source edit of the first paragraph alone."""
        super().setUp()
        env = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com"}
        env.update(GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@example.com")

        def git(*args):
            subprocess.run(["git", *args], cwd=self.src, env=env, check=True, capture_output=True)

        git("init", "-q")
        git("add", "--", "kr", "en")
        git("commit", "-qm", "both")
        self.kr.write_text(self.kr.read_text(encoding="utf-8").replace("ref 42.", "ref 42, more."), encoding="utf-8")
        git("commit", "-qam", "source")
        patcher = mock.patch.object(pair_service, "LAG_EVERY", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_stale_list_is_never_written(self):
        self.startup.maintain()
        text = self.pins_md()
        self.assertIn("\n## 원문이 앞선 문단 1곳 — `ms` → `en`\n", text)
        self.assertIn("\n- kr/main.tex L3-L3 → en/main.tex L3-L3 · 원문 바뀜 · 번역문 ", text)
        self.edit()
        self.pin(3)
        text = self.pins_md()
        self.assertIn(" · 원문이 앞선 문단: 다시 계산 중", text)
        self.assertNotIn("## 원문이 앞선 문단", text)
        self.startup.maintain()
        text = self.pins_md()
        self.assertNotIn("다시 계산 중", text)
        self.assertIn("\n## 원문이 앞선 문단 2곳 — `ms` → `en`\n", text)
