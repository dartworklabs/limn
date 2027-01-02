"""Editing service and HTTP behavior over real pin storage and explicit collaborators."""

import json
import os
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

from limn.pins import mentions
from limn.pins.editing import service as add_edit
from limn.pins.editing.moved_rules import moved_place
from limn.pins.editing.rules import AddRequest, EditRequest, LinePlace, NoteTooLong, SourceChanged, StaleEdit
from limn.pins.editing.values import NOTE_MAX
from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.lookup import followed_from
from limn.pins.mentions import NoteTags
from limn.pins.model import LineSpan, OpenPin, PinNotFound, parse_pin
from limn.pins.thread import pin_reopened_in_round
from limn.runtime.documents import Doc
from limn.security.access import LOCAL_ACTOR
from limn.web.errors import InputRejected

from helpers import (
    TEX,
    Base,
    add_pin,
    edit_pin,
    fresh_runtime,
    ps,
    record_of,
)
from helpers_access import ALICE_ACTOR, BOB_ACTOR, AccessBase
from helpers_authority import post_authority
from helpers_cpu import within_cpu
from helpers_pin_service import STAMP, ServiceBase


class AddAndEdit(ServiceBase):
    """add_pin and edit_pin around the editing feature rules."""

    def test_add_writes_the_pin_then_emits_its_notices(self):
        """A new pin is stored with the next id, where its file is and the current build; mention and assigned
        notices are emitted after the write, in one call."""
        tags = NoteTags(("bob@example.com",), ["bob@example.com"])
        self.ctx = self.context(note_tags=lambda *a: tags)
        place = LinePlace(
            {"file": str(self.tex), "name": "main.tex", "lo": 2, "hi": 3, "page": 1},
            frozenset({"file", "lo", "hi", "page"}),
        )
        pin = add_edit.add_pin(
            self.ctx,
            self.doc,
            AddRequest(place, "hi @Bob", assignee="bob@example.com"),
            post_authority(self.ctx.store, ALICE_ACTOR, "add", self.doc),
        )
        self.assertIsInstance(pin, OpenPin)
        stored = self.pin(1)
        self.assertEqual(
            (stored["at"], stored["file_rel"], stored["pdf_build"], stored["doc"], stored["mentions"]),
            (STAMP, "main.tex", "pages", "main", ["bob@example.com"]),
        )
        self.assertEqual(
            self.rec.emitted,
            [
                [
                    {"type": "mention", "pin": 1, "to": ["bob@example.com"]},
                    {"type": "assigned", "pin": 1, "to": ["bob@example.com"]},
                ]
            ],
        )
        self.assertEqual(self.add(), 2)

    def test_a_pin_handed_to_an_agent_assigns_nobody(self):
        """An agent is no person to tell: neither a new pin for one nor an edit that hands a person's pin to one makes an
        assigned notice."""
        place = LinePlace(
            {"file": str(self.tex), "name": "main.tex", "lo": 2, "hi": 3, "page": 1},
            frozenset({"file", "lo", "hi", "page"}),
        )

        def add(assignee: str) -> int:
            """The id of a new pin handed to assignee."""
            author = post_authority(self.ctx.store, ALICE_ACTOR, "add", self.doc)
            request = AddRequest(place, "note", assignee=assignee)
            return add_edit.add_pin(self.ctx, self.doc, request, author).record["id"]

        def assigned() -> list[list[str]]:
            """Whom the assigned notices of the last action go to."""
            return [event["to"] for event in self.rec.emitted[-1] if event and event["type"] == "assigned"]

        add("agent")
        self.assertEqual(assigned(), [])
        pid = add("bob@example.com")
        self.assertEqual(assigned(), [["bob@example.com"]])
        editor = post_authority(self.ctx.store, ALICE_ACTOR, "edit", pid)
        add_edit.edit_pin(self.ctx, pid, EditRequest(base_rev=0, assignee="agent"), editor)
        self.assertEqual(self.pin(pid)["assignee"], "agent")
        self.assertEqual(assigned(), [])

    def python_script(self):
        """A drawing script figs/a.py in the manuscript folder whose lines 2 and 4 are # comments -> its LinePlace
        builder: place(lo, hi) is the place of lines lo..hi."""
        script = self.ms / "figs" / "a.py"
        script.parent.mkdir()
        script.write_text("x = 0\n# July cell\ncell = month(7)\n# TODO bigger\n", encoding="utf-8")

        def place(lo: int, hi: int) -> LinePlace:
            """The place of lines lo..hi of the script."""
            return LinePlace(
                {"file": str(script), "name": "a.py", "lo": lo, "hi": hi, "page": 1},
                frozenset({"file", "lo", "hi", "page"}),
            )

        return place

    def test_a_pin_on_a_python_script_is_anchored_past_its_hash_comments(self):
        """add_pin on lines 2-4 of a .py script, which open and close on # comments, anchors on the code between
        them, with the offsets recorded."""
        place = self.python_script()
        pin = add_edit.add_pin(
            self.ctx,
            self.doc,
            AddRequest(place(2, 4), "n"),
            post_authority(self.ctx.store, ALICE_ACTOR, "add", self.doc),
        )
        self.assertEqual(
            self.pin(pin.record["id"])["anchor"],
            {"head": "cell = month(7)", "tail": "cell = month(7)", "head_off": 1, "tail_off": 1},
        )

    def test_an_edit_that_moves_a_python_pin_re_anchors_past_its_hash_comments(self):
        """edit_pin moving a .py pin to lines 1-2 (code, then a # comment) anchors on the code line alone."""
        place = self.python_script()
        pid = add_edit.add_pin(
            self.ctx,
            self.doc,
            AddRequest(place(3, 3), "n"),
            post_authority(self.ctx.store, ALICE_ACTOR, "add", self.doc),
        ).record["id"]
        out = add_edit.edit_pin(
            self.ctx, pid, EditRequest(base_rev=0, lo=1, hi=2), post_authority(self.ctx.store, ALICE_ACTOR, "edit", pid)
        )
        self.assertIsInstance(out, OpenPin)
        self.assertEqual(self.pin(pid)["anchor"], {"head": "x = 0", "tail": "x = 0", "head_off": 0, "tail_off": 1})

    def test_an_edit_refusal_writes_nothing_and_notifies_nobody(self):
        """A stale base_rev comes back as StaleEdit; pins.jsonl keeps its bytes and the emit gets no notice."""
        pid = self.add()
        before = self.pins_bytes()
        self.rec.emitted.clear()
        out = add_edit.edit_pin(
            self.ctx, pid, EditRequest(base_rev=5, note="new"), post_authority(self.ctx.store, BOB_ACTOR, "edit", pid)
        )
        self.assertIsInstance(out, StaleEdit)
        self.assertEqual(self.pins_bytes(), before)
        self.assertEqual(self.rec.emitted, [[]])

    def test_an_accepted_edit_is_written_in_place(self):
        """A note edit with the current base_rev rewrites the record, bumps rev and records who edited."""
        pid = self.add()
        out = add_edit.edit_pin(
            self.ctx, pid, EditRequest(base_rev=0, note="new"), post_authority(self.ctx.store, BOB_ACTOR, "edit", pid)
        )
        self.assertIsInstance(out, OpenPin)
        self.assertEqual(
            (self.pin(pid)["note"], self.pin(pid)["rev"], self.pin(pid)["edited_by"]["login"]),
            ("new", 1, "bob@example.com"),
        )

    def test_edit_of_a_missing_pin_is_a_named_miss(self):
        """No pin with the id: PinNotFound, nothing written."""
        self.assertEqual(
            add_edit.edit_pin(
                self.ctx, 9, EditRequest(base_rev=0, note="x"), post_authority(self.ctx.store, BOB_ACTOR, "edit", 9)
            ),
            PinNotFound(9),
        )
        self.assertEqual(self.pins_bytes(), b"")


class NoteAppend(Base):
    """An edit with note_append adds to the note in place (one line, undoable), needs no base_rev, and is refused
    without a change when it is empty or would take the note over NOTE_MAX."""

    def test_note_append_then_undo(self):
        pid = self.add(note="원본")
        p0 = self.pin(pid)
        p1 = record_of(edit_pin(pid, {"note_append": "추가 텍스트"}, dict(LOCAL_ACTOR)))
        self.assertIn("추가 텍스트", p1["note"])
        self.assertIn("(추가 ", p1["note"])
        self.assertEqual(len(ps.APP.C.pins_jsonl.read_text().splitlines()), 1)  # line count unchanged
        undone = record_of(edit_pin(pid, {"note": p0["note"], "base_rev": p1["rev"]}, dict(LOCAL_ACTOR)))
        self.assertEqual(undone["note"], p0["note"])

    def test_note_append_does_not_need_base_rev(self):
        pid = self.add()
        p = record_of(edit_pin(pid, {"note_append": "x"}, dict(LOCAL_ACTOR)))
        self.assertIn("x", p["note"])

    def test_note_append_empty_string_rejected(self):
        """An empty note_append is refused (note_append_empty) and changes nothing."""
        pid = self.add(note="원본")
        empty = InputRejected("덧붙일 메모가 비어 있습니다.", "note_append_empty")
        self.assertEqual(edit_pin(pid, {"note_append": ""}, dict(LOCAL_ACTOR)), empty)
        self.assertEqual(edit_pin(pid, {"note_append": "   "}, dict(LOCAL_ACTOR)), empty)  # whitespace only too
        self.assertEqual(self.pin(pid)["note"], "원본")  # unchanged since it was rejected

    def test_note_append_over_note_max_combined_is_rejected(self):
        pid = self.add(note="x" * (NOTE_MAX - 20))  # only 20 chars of headroom
        # under the per-field cap (2000), over it once combined
        refused = edit_pin(pid, {"note_append": "y" * 100}, dict(LOCAL_ACTOR))
        self.assertIsInstance(refused, NoteTooLong)
        self.assertEqual(refused.limit, NOTE_MAX)
        self.assertEqual(len(self.pin(pid)["note"]), NOTE_MAX - 20)  # unchanged length since it was rejected
        self.assertEqual(self.pin(pid)["rev"], 0)


class MentionsOnEdit(Base):
    """An edit notifies only newly tagged people, a self-tag is never stored or addressed, and a reopen after a confirm
    still marks the pin reopened."""

    S = {"login": "bob@example.com", "name": "Bob Park"}

    W = {"login": "wendy@example.com", "name": "Wendy Kim"}

    def setUp(self):
        super().setUp()

    def events(self):
        return ps.APP.notices.read()[0]

    def test_edit_adds_mention_event_only_for_new_names(self):
        ps.APP.people_directory.record(dict(self.W))
        ps.APP.people_directory.record(dict(self.S))
        pid = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "note": "@Wendy Kim 봐 주세요"}, dict(LOCAL_ACTOR)
        ).record["id"]
        edit_pin(pid, {"note": "@Wendy Kim @Bob Park 봐 주세요", "base_rev": 0}, dict(LOCAL_ACTOR))
        self.assertEqual(
            [(e["type"], e["to"]) for e in self.events()],
            [("mention", [self.W["login"]]), ("mention", [self.S["login"]])],
        )
        edit_pin(pid, {"note": "그냥 메모", "base_rev": 1}, dict(LOCAL_ACTOR))
        self.assertNotIn("mentions", self.pin(pid))

    def test_reopen_after_confirm_marks_reopened_symbol_not_just_first_round_msg(self):
        """A confirmation before reopening must not hide the reopened marker in the current thread round."""
        # observed bug: reopening after a confirm made the round start with [confirm, reopen, ...], so the
        # "reopened" marker was missing (the old check only looked at "is the round's first message a
        # reopen?"). pin_reopened_in_round() now skips over confirm.
        pid = self.add()
        ps.APP.pin_lifecycle.close_pin(
            pid,
            post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", pid),
            CloseRequest(reply="고침"),
        )
        ps.APP.pin_lifecycle.confirm_pin(
            pid, post_authority(ps.APP.pin_lifecycle.context().store, dict(self.S), "confirm", pid)
        )
        ps.APP.pin_lifecycle.reopen_pin(
            pid,
            post_authority(ps.APP.pin_lifecycle.context().store, dict(self.S), "reopen", pid),
            reason="다시 봐 주세요",
        )
        self.assertTrue(pin_reopened_in_round(parse_pin(self.pin(pid)).core.thread))
        md = ps.APP.C.pins_md.read_text(encoding="utf-8")
        row = next(ln for ln in md.splitlines() if ln.startswith("| %d " % pid))
        self.assertIn("다시 열림", row)

    def test_self_mention_never_becomes_addressed(self):
        """Self-tags create no addressed recipient, while a reply still records tags of other people."""
        ps.APP.people_directory.record(dict(self.W))
        ps.APP.people_directory.record(dict(self.S))
        pid = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "note": "@Wendy Kim 셀프 태그", "kind_req": "question"},
            dict(self.W),
        ).record["id"]
        p = self.pin(pid)
        self.assertNotIn("mentions", p)  # a self-@mention isn't stored
        self.assertEqual(mentions.addressed_to(parse_pin(p)), [])
        msg = ps.APP.pin_lifecycle.reply_pin(
            pid,
            "@Bob Park 님 확인 부탁드립니다 @Wendy Kim",
            post_authority(ps.APP.pin_lifecycle.context().store, dict(self.W), "reply", pid),
        ).record["thread"][-1]
        self.assertEqual(msg["mentions"], [self.S["login"]])


class PinKindAndThread(Base):
    """Kind requests are validated, stored only when given, and remain editable on closed pins."""

    S = {"login": "bob@example.com", "name": "Bob Park"}

    def test_kind_req_stored_only_when_given_and_validated(self):
        """kind_req is stored only when given, and an unknown value is refused (bad_kind_req)."""
        q = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "note": "구간의 정의는?", "kind_req": "question"},
            dict(self.S),
        ).record["id"]
        f = self.add()
        self.assertEqual(self.pin(q)["kind_req"], "question")
        self.assertNotIn("kind_req", self.pin(f))  # an old-style call (agent curl) has no field = fix request
        self.assertEqual(
            add_pin({"file": str(self.main), "lo": 4, "hi": 5, "kind_req": "ask"}, dict(self.S)),
            InputRejected("kind_req 는 fix|question 중 하나입니다.", "bad_kind_req"),
        )

    def test_edit_switches_kind_even_on_closed_pin(self):
        """Changing request kind remains valid after closing and preserves the requested fix/question value."""
        pid = self.add()
        p = record_of(edit_pin(pid, {"kind_req": "question", "base_rev": 0}, dict(self.S)))
        self.assertEqual(p["kind_req"], "question")
        ps.APP.pin_lifecycle.close_pin(
            pid, post_authority(ps.APP.pin_lifecycle.context().store, dict(self.S), "close", pid), CloseRequest()
        )
        p = record_of(edit_pin(pid, {"kind_req": "fix", "base_rev": self.pin(pid)["rev"]}, dict(self.S)))
        self.assertEqual(p["kind_req"], "fix")


class SavedOnTheLinesPicked(AccessBase):
    """A pin whose request says which version of the file its lines were counted in (src_mtime) is saved on the text
    that was picked, wherever the manuscript has it by then, or not at all. Driven over HTTP the way a client is: the
    version comes from the snippet that showed the lines."""

    PARAGRAPH = TEX.splitlines()[3:5]  # lines 4-5
    BODY = TEX.splitlines()[7:9]  # lines 8-9

    def lines(self):
        """main.tex's lines now."""
        return self.main.read_text(encoding="utf-8").splitlines()

    def rewrite(self, *lines):
        """Save the manuscript with these lines, a second later than it was."""
        later = self.main.stat().st_mtime + 1
        self.main.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(self.main, (later, later))

    def shown(self, lo, hi):
        """The version of the file in which GET /api/snippet shows lines lo..hi: its src_mtime."""
        code, answer = self.call("GET", "/api/snippet?file=main.tex&lo=%d&hi=%d" % (lo, hi))
        self.assertEqual(code, 200, answer)
        return answer["src_mtime"]

    def body(self, lo, hi, **extra):
        """A POST /api/pin body for lines lo..hi of main.tex."""
        return {"file": str(self.main), "lo": lo, "hi": hi, "page": 1, "note": "n", **extra}

    def saved(self, body):
        """POST /api/pin -> (the answer, the stored record); fails the test unless it is a 200."""
        code, answer = self.call("POST", "/api/pin", body)
        self.assertEqual(code, 200, answer)
        return answer, self.pin(answer["id"])

    def state_files(self):
        """Every file of the state folder with its bytes."""
        root = Path(self.tmp.name).resolve() / "state"
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}

    def assert_not_saved(self, body):
        """POST /api/pin is 409 source_changed with the sentence a person reads, and no state file changed."""
        before = self.state_files()
        code, answer = self.call("POST", "/api/pin", body)
        self.assertEqual((code, answer.get("reason")), (409, "source_changed"), answer)
        self.assertEqual(answer["error"], "원고가 바뀌어 고른 글을 찾지 못했습니다 — 자리를 다시 골라 주세요")
        self.assertEqual(self.state_files(), before)

    def test_lines_added_above_since_the_pick_move_the_pin_with_its_text(self):
        """Five lines added above the picked paragraph before the save: the pin is on the paragraph, the answer says
        where, and the dragged lines moved with it."""
        version = self.shown(8, 9)
        self.rewrite("% new", "% new", "% new", "% new", "% new", *self.lines())
        answer, pin = self.saved(self.body(8, 9, raw_lo=9, raw_hi=9, src_mtime=version))
        self.assertEqual(answer, {"id": pin["id"], "moved": {"lo": 13, "hi": 14}})
        self.assertEqual((pin["lo"], pin["hi"], pin["raw_lo"], pin["raw_hi"]), (13, 14, 14, 14))
        self.assertEqual(self.lines()[pin["lo"] - 1 : pin["hi"]], self.BODY)
        self.assertEqual(pin["anchor"]["head"], self.BODY[0])

    def test_lines_removed_above_since_the_pick_move_the_pin_with_its_text(self):
        """The first paragraph removed before the save: the pin on the second one moves up with it."""
        version = self.shown(8, 9)
        self.rewrite(*self.lines()[:3], *self.lines()[6:])
        answer, pin = self.saved(self.body(8, 9, src_mtime=version))
        self.assertEqual(answer["moved"], {"lo": 5, "hi": 6})
        self.assertEqual(self.lines()[pin["lo"] - 1 : pin["hi"]], self.BODY)

    def test_an_edit_that_leaves_the_numbers_alone_is_answered_with_them(self):
        """A line added below the range is another version too: moved is there and names the lines that were sent."""
        version = self.shown(4, 5)
        self.rewrite(*self.lines(), "% the end")
        answer, pin = self.saved(self.body(4, 5, src_mtime=version))
        self.assertEqual((answer["moved"], pin["lo"], pin["hi"]), ({"lo": 4, "hi": 5}, 4, 5))

    def test_a_pick_near_the_end_is_followed_into_a_shorter_file(self):
        """The numbers are of a longer file than the one there now: they are followed, not refused as out of range."""
        version = self.shown(19, 19)
        tail = self.lines()[18]
        self.rewrite(*self.lines()[7:])
        answer, pin = self.saved(self.body(19, 19, src_mtime=version))
        self.assertEqual((answer["moved"], self.lines()[pin["lo"] - 1]), ({"lo": 12, "hi": 12}, tail))

    def test_an_edit_between_the_drag_and_the_edge_of_the_range_leaves_the_drag_on_its_own_line(self):
        """The person dragged line 9 and kept rung 4-9; a line added at 6 widens the range and moves the drag by one.
        When the dragged line itself is gone, the drag becomes the range."""
        version = self.shown(4, 9)
        self.rewrite(*self.lines()[:5], "% between", *self.lines()[5:])
        _, pin = self.saved(self.body(4, 9, raw_lo=9, raw_hi=9, src_mtime=version))
        self.assertEqual([pin[key] for key in ("lo", "hi", "raw_lo", "raw_hi")], [4, 10, 10, 10])
        version = self.shown(4, 10)
        self.rewrite(*[line for line in self.lines() if line != self.BODY[0]])
        _, pin = self.saved(self.body(4, 10, raw_lo=9, raw_hi=9, src_mtime=version))
        self.assertEqual([pin[key] for key in ("lo", "hi", "raw_lo", "raw_hi")], [4, 9, 4, 9])

    def test_text_that_is_gone_or_rewritten_saves_nothing(self):
        """The picked paragraph removed, or replaced by other sentences: 409 source_changed, and no pin, id or
        re-sync is written."""
        for label, instead in (("removed", []), ("rewritten", ["Another sentence altogether.", "And one more."])):
            with self.subTest(label=label):
                self.rewrite(*TEX.splitlines())
                version = self.shown(4, 5)
                self.rewrite("% above", *self.lines()[:3], *instead, *self.lines()[5:])
                self.assert_not_saved(self.body(4, 5, src_mtime=version))

    def test_a_version_the_server_does_not_have_saves_nothing(self):
        """A version no answer gave, one pushed out by many later ones, and one from before a restart cannot be
        followed: 409, although the numbers are inside the file."""
        self.shown(4, 5)
        self.assert_not_saved(self.body(4, 5, src_mtime=12.5))
        first = self.shown(4, 5)
        for i in range(SyncedCopies.COUNTED_VERSIONS):
            self.rewrite("% edit " + str(i), *self.lines())
            self.shown(4, 5)
        self.assert_not_saved(self.body(4, 5, src_mtime=first))
        version = self.shown(4, 5)
        self.rewrite("% above", *self.lines())
        fresh_runtime()
        self.assert_not_saved(self.body(4, 5, src_mtime=version))

    def test_a_pick_is_followed_through_fifteen_later_versions(self):
        """The sixteen versions docs/handbook/api.md names: a pick kept open while others read the file in fifteen
        newer versions is still saved on its text."""
        version = self.shown(4, 5)
        for i in range(15):
            self.rewrite("% edit " + str(i), *self.lines())
            self.shown(4, 5)
        answer, pin = self.saved(self.body(4, 5, src_mtime=version))
        self.assertEqual(answer["moved"], {"lo": 19, "hi": 20})
        self.assertEqual(self.lines()[pin["lo"] - 1 : pin["hi"]], self.PARAGRAPH)

    def test_a_restart_does_not_refuse_a_pick_of_the_file_as_it_is(self):
        """After a restart the unchanged file needs no kept version: the save goes through as before."""
        version = self.shown(4, 5)
        fresh_runtime()
        answer, _ = self.saved(self.body(4, 5, src_mtime=version))
        self.assertEqual(list(answer), ["id"])

    def test_two_texts_in_one_clock_tick_save_nothing(self):
        """The manuscript written twice under one mtime: the version names either text, so the save is 409."""
        version = self.shown(4, 5)
        self.rewrite("% above", *self.lines())
        os.utime(self.main, (version, version))
        self.assert_not_saved(self.body(4, 5, src_mtime=version))

    def test_without_the_version_or_with_the_current_one_nothing_differs(self):
        """A request that names no version, null for it, or the version the file has is answered and stored alike,
        byte for byte, and the record never holds the version."""
        version = self.shown(4, 5)
        seen = []
        for extra in ({}, {"src_mtime": None}, {"src_mtime": version}):
            with self.subTest(extra=extra):
                answer, pin = self.saved(self.body(4, 5, raw_lo=4, raw_hi=4, **extra))
                self.assertEqual(list(answer), ["id"])
                self.assertNotIn("src_mtime", pin)
                seen.append(json.dumps({**pin, "id": 0, "at": ""}))
        self.assertEqual(seen, [seen[0]] * 3)

    def test_without_the_version_a_changed_file_is_taken_by_its_numbers(self):
        """An agent that names no version gets the lines it sent on the file as it is, as always."""
        self.rewrite("% above", *self.lines())
        answer, pin = self.saved(self.body(4, 5))
        self.assertEqual((list(answer), pin["lo"], pin["hi"]), (["id"], 4, 5))

    def test_a_version_that_is_no_finite_number_is_refused(self):
        """A string, a boolean, a list and a number too large for a float: 400 not_number, on a new pin and on a
        re-placement. (NaN and Infinity are no JSON, and are refused with the body.)"""
        pid = self.add()
        for value in ("1.5", True, [1], 10**400):
            with self.subTest(value=value):
                code, answer = self.call("POST", "/api/pin", self.body(4, 5, src_mtime=value))
                self.assertEqual((code, answer["reason"]), (400, "not_number"))
                loc = {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "src_mtime": value}
                code, answer = self.call("POST", "/api/pins/%d/edit" % pid, {"base_rev": 0, "loc": loc})
                self.assertEqual((code, answer["reason"]), (400, "not_number"))

    def test_a_range_no_version_can_have_is_still_refused_as_one(self):
        """hi before lo, or a line 0, is 400 range_outside_file whichever version it is said to be counted in; so is a
        range past the end of the version the file has."""
        version = self.shown(4, 5)
        for lo, hi, counted in ((5, 4, 12.5), (0, 1, 12.5), (4, 999, version)):
            with self.subTest(lo=lo, hi=hi):
                code, answer = self.call("POST", "/api/pin", self.body(lo, hi, src_mtime=counted))
                self.assertEqual((code, answer["reason"]), (400, "range_outside_file"))

    def test_a_suggestion_is_compared_with_the_lines_the_pin_moved_to(self):
        """A suggested edit written on the picked text is saved with the moved pin; one whose text was edited inside
        is told the text now, on the lines the pin would have."""
        version = self.shown(8, 9)
        suggest = {"base": "\n".join(self.BODY), "text": "Body."}
        self.rewrite("% above", *self.lines())
        answer, pin = self.saved(self.body(8, 9, src_mtime=version, suggest=suggest))
        self.assertEqual((answer["moved"], pin["suggest"]["base"]), ({"lo": 9, "hi": 10}, suggest["base"]))
        version = self.shown(9, 10)
        self.rewrite("% above", *[line.replace("gammaunique", "gammaedited") for line in self.lines()])
        code, answer = self.call("POST", "/api/pin", self.body(9, 10, src_mtime=version, suggest=suggest))
        self.assertEqual((code, answer["reason"]), (409, "suggest_base_changed"))
        self.assertEqual(answer["current"], "\n".join(self.BODY).replace("gammaunique", "gammaedited"))

    def test_a_repeated_save_is_answered_with_its_pin_whatever_happened_to_the_text(self):
        """The answer of a keyed save was lost and the paragraph was removed since: the repeat is the pin that was
        saved, not a refusal. Another key is refused."""
        body = self.body(4, 5, src_mtime=self.shown(4, 5))
        first, _ = self.saved({**body, "idem": "q-0123456789abcdef"})
        self.rewrite(*self.lines()[:3], *self.lines()[5:])
        again, _ = self.saved({**body, "idem": "q-0123456789abcdef"})
        self.assertEqual(again, {"id": first["id"], "replay": True})
        self.assert_not_saved({**body, "idem": "q-fedcba9876543210"})

    def test_lines_counted_in_a_drawn_source_are_followed_too(self):
        """A Markdown document's lines are counted by GET /api/source: its src_mtime follows them the same way."""
        plan = self.src / "plan.md"
        plan.write_text("# Plan\n\nThe paragraph.\n", encoding="utf-8")
        doc = Doc("plan", "Plan", "markdown", self.src, plan, paths=ps.APP.C.paths)
        ps.APP.set_docs([ps.APP.docs[0], doc])
        code, source = self.call("GET", "/api/source?doc=plan")
        self.assertEqual(code, 200, source)
        plan.write_text("# Plan\n\nBefore it.\n\nThe paragraph.\n", encoding="utf-8")
        os.utime(plan, (source["src_mtime"] + 1, source["src_mtime"] + 1))
        body = {"file": str(plan), "lo": 3, "hi": 3, "note": "n", "src_mtime": source["src_mtime"]}
        code, answer = self.call("POST", "/api/pin?doc=plan", body)
        self.assertEqual((code, answer.get("moved")), (200, {"lo": 5, "hi": 5}), answer)

    def replace_place(self, pid, base_rev, lo, hi, **loc):
        """Pick pin pid's place again on lines lo..hi -> (status, answer)."""
        return self.call(
            "POST",
            "/api/pins/%d/edit" % pid,
            {"base_rev": base_rev, "loc": {"file": str(self.main), "lo": lo, "hi": hi, "page": 1, **loc}},
        )

    def test_a_place_picked_again_is_saved_on_the_text_picked(self):
        """The same rule for a pin's place picked again: moved with its text and answered, anchored there. The edit is
        below the pin's old lines, which a re-sync would otherwise have moved, and that is a changed pin."""
        pid = self.add(4, 5)
        version = self.shown(8, 9)
        self.rewrite(*self.lines()[:6], "% between", "% between", *self.lines()[6:])
        code, answer = self.replace_place(pid, 0, 8, 9, src_mtime=version)
        self.assertEqual((code, answer.get("moved")), (200, {"lo": 10, "hi": 11}), answer)
        pin = self.pin(pid)
        self.assertEqual((pin["lo"], pin["hi"], pin["anchor"]["head"]), (10, 11, self.BODY[0]))
        self.assertNotIn("src_mtime", pin)

    def test_a_place_picked_again_whose_text_is_gone_leaves_the_pin_alone(self):
        """409 source_changed without a pin, and the pin keeps its place and rev; a pin somebody closed or changed is
        answered as that first."""
        pid = self.add(4, 5)
        version = self.shown(8, 9)
        self.rewrite(*self.lines()[:7], *self.lines()[9:])
        code, answer = self.replace_place(pid, 0, 8, 9, src_mtime=version)
        self.assertEqual((code, answer["reason"]), (409, "source_changed"), answer)
        self.assertNotIn("pin", answer)
        pin = self.pin(pid)
        self.assertEqual((pin["lo"], pin["hi"], pin["anchor"]["head"]), (4, 5, self.PARAGRAPH[0]))
        self.assertEqual(pin["rev"], 0)
        self.assertNotIn("edited_at", pin)
        code, answer = self.replace_place(pid, 7, 8, 9, src_mtime=version)
        self.assertEqual((code, answer["reason"]), (409, "conflict"), answer)

    def test_a_place_picked_again_without_the_version_answers_as_before(self):
        """No version, or the one the file has: the answer is ok and pin alone."""
        pid = self.add(4, 5)
        for rev, extra in enumerate(({}, {"src_mtime": self.shown(8, 9)})):
            with self.subTest(extra=extra):
                code, answer = self.replace_place(pid, rev, 8 + rev, 9, **extra)
                self.assertEqual((code, list(answer)), (200, ["ok", "pin"]), answer)


# A manuscript of few distinct lines, blanks and copies among them: where a line diff has the most to confuse.
_LINES = st.lists(st.sampled_from(["", "a", "b", "c", "\\end{x}", "% note"]), max_size=6)


class FollowedText(unittest.TestCase):
    """moved_place over followed_from, the two lines of the file apart by an edit outside the picked range."""

    @given(_LINES, _LINES.filter(bool), _LINES, _LINES, _LINES)
    @settings(max_examples=600, deadline=None)
    def test_an_edit_outside_the_range_never_moves_the_pin_to_other_text(self, above, picked, below, above2, below2):
        """Whatever was added or removed above and below the picked lines, the place now reads as what was picked, or
        there is no place: never other lines."""
        counted, now = above + picked + below, above2 + picked + below2
        lo, hi = len(above) + 1, len(above) + len(picked)
        fields = {"file": "/ms/main.tex", "name": "main.tex", "lo": lo, "hi": hi, "page": 1, "raw_lo": lo, "raw_hi": hi}
        place = LinePlace(fields, frozenset({"file", "lo", "hi"}), counted_in=1.0)
        moved = moved_place(place, followed_from(counted, now))
        if not isinstance(moved, SourceChanged):
            self.assertEqual(now[moved.lo - 1 : moved.hi], picked)
            self.assertEqual((moved.fields["raw_lo"], moved.fields["raw_hi"]), (moved.lo, moved.hi))

    @given(_LINES, _LINES.filter(bool), _LINES, st.lists(st.sampled_from("abcx"), max_size=12), st.data())
    @settings(max_examples=600, deadline=None)
    def test_the_dragged_lines_stay_inside_the_range(self, above, picked, below, now, data):
        """Whatever the file became, the dragged lines of a place are lines of its range, as they were."""
        lo, hi = len(above) + 1, len(above) + len(picked)
        first = data.draw(st.integers(lo, hi))
        last = data.draw(st.integers(first, hi))
        fields = {"file": "/ms/main.tex", "name": "main.tex", "lo": lo, "hi": hi, "page": 1}
        fields.update(raw_lo=first, raw_hi=last)
        place = LinePlace(fields, frozenset({"file", "lo", "hi"}), counted_in=1.0)
        moved = moved_place(place, followed_from(above + picked + below, now))
        if not isinstance(moved, SourceChanged):
            edges = [moved.fields[key] for key in ("lo", "raw_lo", "raw_hi", "hi")]
            self.assertEqual(edges, sorted(edges))

    def test_a_drag_past_the_range_is_followed_on_its_own(self):
        """Dragged lines that reach past an edge of the range, as a drag does whose range was then made smaller, go where
        their own text went. Lines inside the range that are found outside it now become its edges."""
        down = {(4, 6): (5, 7), (3, 6): (4, 7), (4, 8): (5, 9), (4, 4): (1, 1), (6, 6): (9, 9), (4, 5): (5, 6)}
        for raw, expected in (((3, 6), (4, 7)), ((4, 8), (5, 9)), ((4, 5), (5, 6)), ((4, 4), (5, 7)), ((6, 6), (5, 7))):
            with self.subTest(raw=raw):
                fields = {"file": "/ms/main.tex", "name": "main.tex", "lo": 4, "hi": 6, "page": 1}
                fields.update(raw_lo=raw[0], raw_hi=raw[1])
                place = LinePlace(fields, frozenset({"file", "lo", "hi"}), counted_in=1.0)
                moved = moved_place(place, lambda span: LineSpan(span.file, *down[span.lo, span.hi]))
                self.assertEqual((moved.lo, moved.hi), (5, 7))
                self.assertEqual((moved.fields["raw_lo"], moved.fields["raw_hi"]), expected)

    def test_a_long_range_among_equal_lines_is_followed_without_reading_every_place(self):
        """A table of 30,000 equal rows around one label, picked down to the label, three of its rows since replaced by
        one: the picked lines could start at thousands of places, each read almost to its end. A save asks this while
        it holds the pin lock, so it may not take the seconds that would."""
        text = "0.0,\n" * 15_000 + "peak\n" + "0.0,\n" * 15_000
        now = text.splitlines()
        now[14_997:15_000] = ["9.9,"]
        follow = followed_from(text.splitlines(), now)
        with within_cpu(0.5):
            self.assertEqual(follow(LineSpan("main.tex", 100, 15_001)), LineSpan("main.tex", 100, 14_999))

    @given(st.integers(0, 6), st.integers(0, 6), st.integers(0, 6), st.integers(1, 4))
    def test_text_that_stands_once_is_always_found(self, above, above2, below2, size):
        """Distinct lines moved by any number of lines added or removed around them are followed, never given up."""
        picked = ["picked %d" % i for i in range(size)]
        counted = ["old %d" % i for i in range(above)] + picked
        now = ["new %d" % i for i in range(above2)] + picked + ["below %d" % i for i in range(below2)]
        self.assertEqual(
            followed_from(counted, now)(LineSpan("main.tex", above + 1, above + size)),
            LineSpan("main.tex", above2 + 1, above2 + size),
        )
