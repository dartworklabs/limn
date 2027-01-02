"""Trash service and HTTP behavior over real pin storage and explicit collaborators."""

import io
import json
from contextlib import redirect_stderr

from limn.pins import retention as trash_rules
from limn.pins.model import OpenPin, PinNotFound, TrashedPin, parse_pin
from limn.pins.trash.rules import AlreadyLive, NotInTrash, VerdictByAgent
from limn.pins.trash.service import PinTrash

from helpers_access import ALICE_ACTOR, BOB_ACTOR
from helpers_authority import post_authority
from helpers_pin_service import AGENT, STAMP, ServiceBase, T


class Trash(ServiceBase):
    """drop, restore, the expiry rule, purge and clear."""

    def old_entry(self, pid, days_ago):
        """A Trash entry of pin pid dropped days_ago days before T (local time)."""
        import time as clock

        return {
            "id": pid,
            "file": str(self.tex),
            "lo": 1,
            "hi": 1,
            "dropped_at": clock.strftime("%Y-%m-%d %H:%M:%S", clock.localtime(T - days_ago * 86400)),
        }

    def test_expiry_is_counted_from_dropped_at(self):
        """An entry expires trash_days after dropped_at; one without a readable dropped_at never expires."""
        fresh, old, unknown = (
            TrashedPin.from_record(r) for r in (self.old_entry(1, 29), self.old_entry(2, 31), {"id": 3})
        )
        self.assertEqual(trash_rules.unexpired([fresh, old, unknown], 30, T), [fresh, unknown])
        self.assertIsNone(trash_rules.expires_ts(unknown, 30))
        self.assertFalse(trash_rules.expired(unknown, 30, T + 10**9))

    def test_drop_moves_the_pin_to_the_trash_and_restore_brings_it_back(self):
        """drop takes the pin out of pins.jsonl into the Trash and tells its author; restore puts it back, removes it
        from the Trash, and refuses a second restore (NotInTrash) without touching the Trash file."""
        pid = self.add()
        self.assertIsInstance(
            PinTrash(lambda: self.ctx).drop_pin(
                pid, post_authority(PinTrash(lambda: self.ctx).context().store, BOB_ACTOR, "drop", pid)
            ),
            TrashedPin,
        )
        self.assertIsNone(self.pin(pid))
        self.assertEqual([e.pin.core.id for e in self.store.read_dropped()[0]], [pid])
        self.assertEqual(self.rec.emitted[-1], [{"type": "dropped", "pin": pid, "to": ["alice@example.com"]}])
        self.assertIsInstance(
            PinTrash(lambda: self.ctx).restore_pin(
                pid, post_authority(PinTrash(lambda: self.ctx).context().store, ALICE_ACTOR, "restore", pid)
            ),
            OpenPin,
        )
        self.assertEqual(self.store.read_dropped()[0], [])
        trash_before = self.store.files.dropped.read_bytes()
        self.assertEqual(
            PinTrash(lambda: self.ctx).restore_pin(
                pid, post_authority(PinTrash(lambda: self.ctx).context().store, ALICE_ACTOR, "restore", pid)
            ),
            NotInTrash(pid),
        )
        self.assertEqual(self.store.files.dropped.read_bytes(), trash_before)

    def test_a_restored_pin_stands_in_the_order_of_the_numbers_again(self):
        """The list and pins.md go by the file's order, so the pin comes back between its neighbours."""
        pids = [self.add() for _ in range(3)]
        trash = PinTrash(lambda: self.ctx)
        trash.drop_pin(pids[0], post_authority(self.store, ALICE_ACTOR, "drop", pids[0]))
        trash.restore_pin(pids[0], post_authority(self.store, ALICE_ACTOR, "restore", pids[0]))
        self.assertEqual([pin.core.id for pin in self.store.read_pins()[0]], pids)

    def test_a_pin_without_an_author_goes_to_the_trash_and_tells_nobody(self):
        """A pin written before pins had an author."""
        pid = self.add()
        pins = self.store.files.pins_jsonl
        record = json.loads(pins.read_text(encoding="utf-8"))
        del record["author"]
        pins.write_text(json.dumps(record) + "\n", encoding="utf-8")
        dropped = PinTrash(lambda: self.ctx).drop_pin(pid, post_authority(self.store, BOB_ACTOR, "drop", pid))
        self.assertIsInstance(dropped, TrashedPin)
        self.assertEqual([event for event in self.rec.emitted[-1] if event is not None], [])

    def test_drop_restore_and_purge_keep_the_expired_entries_of_other_pins(self):
        """An operation that rewrites the Trash deletes no entry for its age, whatever the clock says at that moment:
        upkeep does (limn.pins.retention.due_now). An old copy of the pin it is about goes."""
        trash = PinTrash(lambda: self.ctx)
        for name, operation, copy in (
            ("drop", trash.drop_pin, 31),  # a stale copy of the live pin
            ("restore", trash.restore_pin, 1),
            ("purge", trash.purge_pin, 1),
        ):
            for expired in (2, 0):
                with self.subTest(operation=name, expired=expired):
                    pid = self.add()
                    if name != "drop":
                        self.store.write_pins([p for p in self.store.read_pins()[0] if p.core.id != pid])
                    entries = [self.old_entry(pid, copy), self.old_entry(900, 1)]
                    entries += [self.old_entry(901 + i, 31) for i in range(expired)]
                    self.store.write_dropped([TrashedPin.from_record(r) for r in entries])
                    with redirect_stderr(io.StringIO()) as output:
                        operation(pid, post_authority(self.store, ALICE_ACTOR, name, pid, role="owner"))
                    lines = [t for t in output.getvalue().splitlines() if t.startswith("trash: purged")]
                    self.assertEqual(lines, [])
                    left = [e.pin.core.id for e in self.store.read_dropped()[0]]
                    stay = [900, *(901 + i for i in range(expired))]
                    self.assertEqual(sorted(left), sorted(stay + [pid] * (name == "drop")))

    def test_restore_of_a_pin_that_is_live_again_is_refused(self):
        """A live pin refuses restore while its interrupted Trash shadow is removed."""
        pid = self.add()
        self.store.write_dropped([TrashedPin.from_record(dict(self.pin(pid), dropped_at=STAMP))])
        pins = self.pins_bytes()
        self.assertEqual(
            PinTrash(lambda: self.ctx).restore_pin(
                pid, post_authority(PinTrash(lambda: self.ctx).context().store, ALICE_ACTOR, "restore", pid)
            ),
            AlreadyLive(pid),
        )
        self.assertEqual(self.pins_bytes(), pins)
        self.assertEqual(self.store.read_dropped()[0], [])

    def test_a_refused_drop_or_restore_writes_nothing(self):
        """No pin of that number, an agent and a verdict pin in the list and in the Trash, and a number the Trash does
        not hold: every state file stays the file it was."""
        verdict, entry = self.add(), self.add()
        pins = [dict(p.record, verdict="채택") for p in self.store.read_pins()[0]]
        self.store.write_pins([parse_pin(r) for r in pins if r["id"] == verdict])
        self.store.write_dropped([TrashedPin.from_record(dict(r, dropped_at=STAMP)) for r in pins if r["id"] == entry])
        trash = PinTrash(lambda: self.ctx)
        for name, operation, pid, actor, refusal in (
            ("drop", trash.drop_pin, 900, ALICE_ACTOR, PinNotFound),
            ("drop", trash.drop_pin, verdict, AGENT, VerdictByAgent),
            ("restore", trash.restore_pin, 900, ALICE_ACTOR, NotInTrash),
            ("restore", trash.restore_pin, entry, AGENT, VerdictByAgent),
            ("restore", trash.restore_pin, verdict, ALICE_ACTOR, NotInTrash),
        ):
            with self.subTest(operation=name, refusal=refusal.__name__):
                before = self.written()
                self.assertIsInstance(operation(pid, post_authority(self.store, actor, name, pid)), refusal)
                self.assertEqual(self.written(), before)

    def test_a_live_pins_shadow_goes_from_among_other_entries(self):
        """A restore refused because the pin is live takes that pin's old copy out of a Trash that holds others too, and
        does not write the live list."""
        pid = self.add()
        copies = [self.old_entry(900, 1), dict(self.pin(pid), dropped_at=STAMP)]
        self.store.write_dropped([TrashedPin.from_record(r) for r in copies])
        live = self.written()["pins.jsonl"]
        answer = PinTrash(lambda: self.ctx).restore_pin(pid, post_authority(self.store, ALICE_ACTOR, "restore", pid))
        self.assertEqual(answer, AlreadyLive(pid))
        self.assertEqual([entry.pin.core.id for entry in self.store.read_dropped()[0]], [900])
        self.assertEqual(self.written()["pins.jsonl"], live)

    def test_purge_pin_is_audited_outside_the_pin_lock(self):
        """A permanent delete removes the entry, emits `purged` and appends the audit line after releasing the lock;
        a pin not in the Trash is NotInTrash with no audit."""
        pid = self.add()
        PinTrash(lambda: self.ctx).drop_pin(
            pid, post_authority(PinTrash(lambda: self.ctx).context().store, ALICE_ACTOR, "drop", pid)
        )
        self.assertIsInstance(
            PinTrash(lambda: self.ctx).purge_pin(
                pid, post_authority(PinTrash(lambda: self.ctx).context().store, ALICE_ACTOR, "purge", pid)
            ),
            TrashedPin,
        )
        self.assertEqual(self.store.read_dropped()[0], [])
        self.assertEqual(
            self.rec.emitted[-1], [{"type": "purged", "to": [], "pin": pid, "by": {"login": "alice@example.com"}}]
        )
        self.assertEqual(self.rec.audits, [("purged", "alice@example.com", {"pin": pid}, True)])
        self.assertEqual(
            PinTrash(lambda: self.ctx).purge_pin(
                pid, post_authority(PinTrash(lambda: self.ctx).context().store, ALICE_ACTOR, "purge", pid)
            ),
            NotInTrash(pid),
        )
        self.assertEqual(len(self.rec.audits), 1)

    def test_clear_archives_and_is_audited_as_the_authorized_owner(self):
        """clear_pins archives pins.jsonl, emits `cleared` and audits it outside the lock with an explicit owner capability."""
        self.add()
        out = PinTrash(lambda: self.ctx).clear_pins(
            post_authority(
                PinTrash(lambda: self.ctx).context().store,
                {"login": "local", "name": "Owner"},
                "clear",
                None,
                role="owner",
            )
        )
        self.assertEqual(out["cleared"], 1)
        self.assertTrue((self.state / out["archive"]).exists())
        self.assertFalse(self.store.files.pins_jsonl.exists())
        self.assertEqual(self.rec.audits, [("cleared", "local", {"n": 1, "archive": out["archive"]}, True)])
