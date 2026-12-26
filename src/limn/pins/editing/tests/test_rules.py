"""Editing rules - the edit rules and the new-pin records, tested directly with records and no store, clock or HTTP.

The HTTP contract of POST /api/pin and /api/pins/{id}/edit (statuses, messages, stored lines, notices) is pinned in
test_server.py, test_service.py and the feature files; here the pure decisions and records are checked on their own (rule R1).

Run: uv run pytest -q src/limn/pins/editing/tests/test_rules.py
"""

import json
import unittest

from limn.pins.editing.rules import (
    AddRequest,
    Anchoring,
    ClosedPinReshaped,
    EditRequest,
    LinePlace,
    Located,
    NoteTooLong,
    PinEdited,
    PinOutsideTree,
    RangeOutsideFile,
    RegionPlace,
    StaleEdit,
    assignment_text,
    decide_edit,
    evolve_edit,
    file_after,
    new_line_pin,
    new_region_pin,
)
from limn.pins.editing.values import ASSIGNEE_AGENT
from limn.pins.model import Agent, DonePin, OpenPin, Person, ReviewPin

ALICE_PERSON = Person("alice@example.com", "Alice Kim", "https://example.com/a.png")
AGENT = Agent("local", "로컬/에이전트")
AT = "2026-09-26 10:00:00"
NOTE_MAX = 2000


def line_record(**extra):
    """A stored line pin at L4-L5 of main.tex, matched by SyncTeX, with one earlier thread entry."""
    record = {
        "file": "/ms/main.tex",
        "name": "main.tex",
        "lo": 4,
        "hi": 5,
        "page": 2,
        "kind": "lines",
        "via": "synctex",
        "score": 0.7,
        "frac": [0.1, 0.2, 0.3, 0.4],
        "note": "old",
        "id": 3,
        "thread": [{"id": 1, "by": {"login": "bob@example.com", "name": "Bob"}, "at": "t0", "text": "hi"}],
        "anchor": {"head": "x"},
        "synced_at": 1.0,
        "rev": 2,
    }
    record.update(extra)
    return record


def decide(pin, count=None, clock="10:00", **fields):
    """decide_edit() on an EditRequest with the given fields, by Alice at AT."""
    return decide_edit(pin, EditRequest(**fields), ALICE_PERSON, AT, clock, count, NOTE_MAX)


def edited(**fields):
    """The PinEdited fact for Alice at AT with the given changes; everything else untouched."""
    base = dict(
        note=None, place=None, lines=None, range_changed=False, scope=None, kind=None, kind_req=None, assignee=None
    )
    base.update(fields)
    return PinEdited(ALICE_PERSON, AT, **base)


class PlaceInvariants(unittest.TestCase):
    """A place constructed inside the application must carry the fields its consumers read without further checks."""

    def test_line_place_rejects_missing_or_invalid_required_fields(self):
        """File, name, ordered positive lines and page are required even when a caller bypasses HTTP parsing."""
        valid = {"file": "/ms/main.tex", "name": "main.tex", "lo": 2, "hi": 3, "page": 1}
        for bad in ({"file": None}, {"lo": None}, {"lo": 0}, {"hi": 1}, {"page": True}, {"name": ""}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                LinePlace({**valid, **bad}, frozenset())

    def test_the_version_a_place_was_counted_in_is_no_part_of_its_record(self):
        """counted_in is a finite number beside the fields: the fields are the same with and without it."""
        fields = {"file": "/ms/main.tex", "name": "main.tex", "lo": 2, "hi": 3, "page": 1}
        place = LinePlace(fields, frozenset(), counted_in=12.5)
        self.assertEqual((place.counted_in, place.fields), (12.5, fields))
        self.assertIsNone(LinePlace(fields, frozenset()).counted_in)
        for bad in (True, "12.5", float("nan"), float("inf")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                LinePlace(fields, frozenset(), counted_in=bad)

    def test_a_line_place_takes_via_map_and_the_figure_scopes(self):
        """A figure pin's line place carries via map, an el/el8/fig scope and an el:<part> kind."""
        for scope in ("el", "el8", "fig"):
            place = LinePlace(
                {"file": "/ms/a.py", "name": "a.py", "lo": 2, "hi": 3, "page": 1, "via": "map", "scope": scope},
                frozenset(),
            )
            self.assertEqual((place.fields["via"], place.fields["scope"]), ("map", scope))

    def test_a_line_place_quote_holds_the_pick_quote_up_to_160_characters(self):
        """A line place carries a quote as long as a pick gives (160 characters, issue #185) and refuses a longer one or
        one that is not text."""
        line = {"file": "/ms/main.tex", "name": "main.tex", "lo": 2, "hi": 3, "page": 1}
        self.assertEqual(LinePlace({**line, "quote": "q" * 160}, frozenset()).fields["quote"], "q" * 160)
        for bad in ("q" * 161, 7):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                LinePlace({**line, "quote": bad}, frozenset())

    def test_line_place_requires_a_named_fraction_to_exist(self):
        """A direct caller cannot claim a replacement frac that would erase the old build identity without coordinates."""
        fields = {"file": "/ms/main.tex", "name": "main.tex", "lo": 2, "hi": 3, "page": 1}
        with self.assertRaises(ValueError):
            LinePlace(fields, frozenset({"frac"}))

    def test_region_place_rejects_missing_or_invalid_required_fields(self):
        """A region always has an absolute PDF, page and a positive area inside that page."""
        valid = {"pdf": "/ms/r.pdf", "name": "r.pdf", "kind": "region", "page": 2, "frac": [0.1, 0.1, 0.2, 0.2]}
        for bad in ({"pdf": None}, {"page": 0}, {"frac": [0, 0, 0, 1]}, {"frac": [0, 0, 2, 1]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                RegionPlace({**valid, **bad})

    def test_place_records_are_snapshots(self):
        """Mutating either the input or an exposed record cannot change a validated place later used for a write."""
        line_fields = {"file": "/ms/main.tex", "name": "main.tex", "lo": 2, "hi": 3, "page": 1}
        line = LinePlace(line_fields, frozenset())
        line_fields["lo"] = 99
        line.fields["hi"] = 99
        self.assertEqual((line.lo, line.hi, line.fields["lo"], line.fields["hi"]), (2, 3, 2, 3))

        region_fields = {"pdf": "/ms/r.pdf", "name": "r.pdf", "kind": "region", "page": 1, "frac": [0, 0, 1, 1]}
        region = RegionPlace(region_fields)
        region_fields["frac"][2] = 0
        region.fields["frac"][2] = 0
        self.assertEqual(region.fields["frac"], [0, 0, 1, 1])

    def test_places_reject_state_fields_and_malformed_optional_values(self):
        """A caller cannot put state or malformed coordinate fields into a location later copied to a pin record."""
        line = {"file": "/ms/main.tex", "name": "main.tex", "lo": 2, "hi": 3, "page": 1}
        for extra in (
            {"done": True},
            {"frac": [0, 0, float("inf"), 1]},
            {"frac": [0, 0, 10**400, 1]},
            {"score": 10**400},
            {"via": "unknown"},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                LinePlace({**line, **extra}, frozenset())
        region = {"pdf": "/ms/r.pdf", "name": "r.pdf", "kind": "region", "page": 1, "frac": [0, 0, 1, 1]}
        with self.assertRaises(ValueError):
            RegionPlace({**region, "thread": []})
        with self.assertRaises(ValueError):
            RegionPlace({**region, "frac": [0, 0, 10**400, 1]})


class DecideEdit(unittest.TestCase):
    """What an edit may do, checked before anything changes; refusals are returned values."""

    def test_closed_pin_refuses_reshaping_but_not_note_level_fields(self):
        """A closed pin keeps its place (409 done) - yet its note, kind_req and assignee may still change."""
        for pin in (
            ReviewPin.from_record(line_record(done=True, review=True)),
            DonePin.from_record(line_record(done=True)),
        ):
            self.assertEqual(decide(pin, base_rev=2, lo=4), ClosedPinReshaped(pin))
            self.assertEqual(decide(pin, base_rev=2, scope="para"), ClosedPinReshaped(pin))
            self.assertEqual(
                decide(
                    pin,
                    base_rev=2,
                    place=LinePlace(
                        {"file": "/ms/main.tex", "name": "main.tex", "lo": 4, "hi": 5, "page": 2}, frozenset()
                    ),
                ),
                ClosedPinReshaped(pin),
            )
            self.assertIsInstance(decide(pin, base_rev=2, note="n", kind_req="question", assignee="agent"), PinEdited)

    def test_stale_base_rev_is_a_conflict_checked_after_the_closed_rule(self):
        """A base_rev other than the stored rev is StaleEdit; a missing rev counts as 0."""
        pin = OpenPin.from_record(line_record())
        self.assertEqual(decide(pin, base_rev=1, note="n"), StaleEdit(pin))
        self.assertIsInstance(decide(OpenPin.from_record(line_record(rev=None)), base_rev=0, note="n"), PinEdited)
        closed = DonePin.from_record(line_record(done=True))
        self.assertEqual(decide(closed, base_rev=1, lo=4), ClosedPinReshaped(closed))

    def test_note_append_merges_under_the_note_with_a_stamp(self):
        """note_append needs no base_rev and goes under the stored note - or the one this edit sets - after "(추가 HH:MM)"."""
        pin = OpenPin.from_record(line_record())
        self.assertEqual(decide(pin, note_append="more").note, "old\n(추가 10:00) more")
        self.assertEqual(decide(pin, base_rev=2, note="new", note_append="more").note, "new\n(추가 10:00) more")
        self.assertEqual(
            decide(OpenPin.from_record(line_record(note="")), note_append="more").note, "(추가 10:00) more"
        )
        full = "n" * (NOTE_MAX - len("\n(추가 10:00) more"))
        self.assertEqual(len(decide(OpenPin.from_record(line_record(note=full)), note_append="more").note), NOTE_MAX)

    def test_merged_note_over_the_limit_is_refused_with_its_length(self):
        """The merged length is what counts, even when the appended text alone is short."""
        pin = OpenPin.from_record(line_record(note="x" * (NOTE_MAX - 5)))
        merged = NOTE_MAX - 5 + 1 + len("(추가 10:00) ") + 3
        self.assertEqual(decide(pin, note_append="yyy"), NoteTooLong(merged, NOTE_MAX))

    def test_lo_hi_needs_a_located_file_and_must_fit_it(self):
        """No line count (file outside the tree) is PinOutsideTree; a range past the file is RangeOutsideFile."""
        pin = OpenPin.from_record(line_record())
        self.assertEqual(decide(pin, count=None, base_rev=2, lo=4, hi=6), PinOutsideTree())
        self.assertEqual(decide(pin, count=10, base_rev=2, hi=11), RangeOutsideFile(10, 4, 11))
        self.assertEqual(decide(pin, count=10, base_rev=2, lo=6), RangeOutsideFile(10, 6, 5))
        self.assertEqual(decide(pin, count=0, base_rev=2, lo=1, hi=1).lines, (1, 1))  # an empty file still has line 1

    def test_lo_hi_on_a_pin_without_lines_is_outside_the_tree(self):
        """A pin whose core has no line span - a region pin, whose lo/hi the parser refuses before this - has no lines
        in the tree to move, whatever the line count."""
        region = OpenPin.from_record(
            {"pdf": "/ms/scan.pdf", "page": 1, "frac": [0.1, 0.1, 0.2, 0.2], "id": 3, "rev": 2}
        )
        self.assertEqual(decide(region, count=10, base_rev=2, lo=1), PinOutsideTree())

    def test_range_changes_when_moved_or_when_the_pin_was_stale(self):
        """The same lines are no change unless the pin had lost its place; one bound alone keeps the stored other."""
        pin = OpenPin.from_record(line_record())
        same = decide(pin, count=10, base_rev=2, lo=4, hi=5)
        self.assertEqual((same.lines, same.range_changed, same.span()), ((4, 5), False, None))
        moved = decide(pin, count=10, base_rev=2, hi=7)
        self.assertEqual((moved.lines, moved.range_changed, moved.span()), ((4, 7), True, (4, 7)))
        stale = decide(OpenPin.from_record(line_record(stale=True)), count=10, base_rev=2, lo=4, hi=5)
        self.assertTrue(stale.range_changed)

    def test_a_line_re_placement_always_changes_the_range(self):
        """place replaces the location, so its lines are re-anchored; lo/hi alongside it are ignored."""
        place = LinePlace(
            {"file": "/ms/main.tex", "name": "main.tex", "lo": 8, "hi": 9, "page": 1},
            frozenset({"file", "lo", "hi"}),
        )
        event = decide(OpenPin.from_record(line_record()), base_rev=2, place=place, lo=1)
        self.assertEqual((event.lines, event.range_changed, event.span()), (None, True, (8, 9)))


class EvolveEdit(unittest.TestCase):
    """How an accepted edit writes the record: in place, keeping field order and the pin's state."""

    def test_line_re_placement_keeps_unnamed_page_and_frac_and_defaults_kind(self):
        """Location fields are replaced as a whole; page/frac the request left out stay, kind falls back to "lines"."""
        record = line_record(scope="raw", quote="q", frac_build="pages")
        place = LinePlace(
            {"file": "/ms/b.tex", "name": "b.tex", "lo": 8, "hi": 9, "page": 1}, frozenset({"file", "lo", "hi"})
        )
        out = evolve_edit(
            OpenPin.from_record(record), edited(place=place, range_changed=True), None, None, None, None
        ).record
        self.assertEqual(
            (out["file"], out["lo"], out["hi"], out["page"], out["frac"], out["kind"]),
            ("/ms/b.tex", 8, 9, 2, [0.1, 0.2, 0.3, 0.4], "lines"),
        )
        for gone in ("via", "score", "scope", "quote"):
            self.assertNotIn(gone, out)
        self.assertEqual(out["frac_build"], "pages")  # frac was not re-placed, so its build identity stays

    def test_line_re_placement_with_frac_forgets_frac_build_and_takes_scope_and_kind_from_the_request(self):
        """A named frac replaces the stored one and drops the legacy frac_build; scope/kind fill in what place lacks."""
        place = LinePlace(
            {"file": "/ms/main.tex", "name": "main.tex", "lo": 4, "hi": 5, "page": 3, "frac": [0, 0, 1, 1]},
            frozenset({"file", "lo", "hi", "page", "frac"}),
        )
        out = evolve_edit(
            OpenPin.from_record(line_record(frac_build="pages")),
            edited(place=place, range_changed=True, scope="para", kind="env"),
            None,
            None,
            None,
            None,
        ).record
        self.assertEqual((out["page"], out["frac"], out["scope"], out["kind"]), (3, [0, 0, 1, 1], "para", "env"))
        self.assertNotIn("frac_build", out)

    def test_the_scope_and_kind_of_the_new_place_win_over_those_beside_it(self):
        """A loc that names its own scope and kind keeps them when the same request names others next to it."""
        fields = {
            "file": "/ms/main.tex",
            "name": "main.tex",
            "lo": 4,
            "hi": 5,
            "page": 1,
            "scope": "env",
            "kind": "table",
        }
        event = edited(place=LinePlace(fields, frozenset(fields)), range_changed=True, scope="para", kind="lines")
        out = evolve_edit(OpenPin.from_record(line_record()), event, None, None, None, None).record
        self.assertEqual((out["scope"], out["kind"]), ("env", "table"))

    def test_region_re_placement_sets_the_region_and_drops_an_unsent_quote(self):
        """A view-only pin's page, frac and pdf_build are replaced; a quote not sent is removed."""
        record = {"pdf": "/ms/r.pdf", "page": 1, "frac": [0, 0, 1, 1], "kind": "region", "quote": "old", "rev": 0}
        place = RegionPlace(
            {
                "pdf": "/ms/r.pdf",
                "name": "r.pdf",
                "kind": "region",
                "page": 2,
                "frac": [0.1, 0.1, 0.2, 0.2],
                "pdf_build": "pages",
            }
        )
        out = evolve_edit(OpenPin.from_record(record), edited(place=place), None, None, None, None).record
        self.assertEqual((out["page"], out["frac"], out["pdf_build"]), (2, [0.1, 0.1, 0.2, 0.2], "pages"))
        self.assertNotIn("quote", out)

    def test_moved_lines_forget_matching_and_take_the_new_anchor(self):
        """A moved range drops via/score; the shell's anchor and synced_at replace the old ones and clear stale/sync."""
        pin = OpenPin.from_record(line_record(stale=True, sync="lost", fill=0.97, rival=False))
        out = evolve_edit(
            pin,
            edited(lines=(4, 7), range_changed=True),
            Located("/ms/main.tex", "main.tex"),
            Anchoring({"head": "y"}, 9.5),
            None,
            None,
        ).record
        self.assertEqual(
            (out["lo"], out["hi"], out["anchor"], out["synced_at"], out["file_rel"]),
            (4, 7, {"head": "y"}, 9.5, "main.tex"),
        )
        for gone in ("via", "score", "fill", "rival", "stale", "sync"):
            self.assertNotIn(gone, out)

    def test_a_place_checks_fill_and_rival(self):
        """A line place with a fill that is not a finite number, or a rival that is not a boolean, is refused as a place."""
        valid = {"file": "/ms/main.tex", "name": "main.tex", "lo": 2, "hi": 3, "page": 1, "via": "map"}
        place = LinePlace({**valid, "score": 0.8, "fill": 0.97, "rival": False}, frozenset())
        self.assertEqual((place.fields["fill"], place.fields["rival"]), (0.97, False))
        for bad in ({"fill": float("nan")}, {"fill": "x"}, {"rival": 1}, {"rival": "no"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                LinePlace({**valid, **bad}, frozenset())

    def test_unmoved_lines_keep_matching_fields(self):
        """Writing the same lo/hi keeps via/score: the range is still the matching result."""
        out = evolve_edit(OpenPin.from_record(line_record()), edited(lines=(4, 5)), None, None, None, None).record
        self.assertEqual((out["via"], out["score"]), ("synctex", 0.7))

    def test_note_mentions_and_note_level_fields_then_edit_stamp_and_rev(self):
        """note, kind_req and the note's @-tags are written; an empty tag list drops mentions; rev goes up by one."""
        pin = DonePin.from_record(line_record(done=True, mentions=["bob@example.com"]))
        out = evolve_edit(pin, edited(note="new", kind_req="question"), None, None, (), None)
        self.assertIsInstance(out, DonePin)
        self.assertEqual((out.record["note"], out.record["kind_req"], out.record["rev"]), ("new", "question", 3))
        self.assertNotIn("mentions", out.record)
        self.assertEqual(
            (out.record["edited_at"], out.record["edited_by"]),
            (AT, {"login": ALICE_PERSON.login, "name": ALICE_PERSON.name}),
        )
        tagged = evolve_edit(
            OpenPin.from_record(line_record()), edited(note="@Bob"), None, None, ["bob@example.com"], None
        )
        self.assertEqual(tagged.record["mentions"], ["bob@example.com"])
        untouched = evolve_edit(
            OpenPin.from_record(line_record(mentions=["x"])), edited(kind_req="fix"), None, None, None, None
        )
        self.assertEqual(untouched.record["mentions"], ["x"])

    def test_a_changed_assignee_leaves_an_assign_entry(self):
        """A new assignee is recorded with an ev=assign thread entry by the editor; the same assignee changes nothing."""
        out = evolve_edit(
            OpenPin.from_record(line_record()), edited(assignee="bob@example.com"), None, None, None, "Bob Park"
        ).record
        self.assertEqual(out["assignee"], "bob@example.com")
        self.assertEqual(
            out["thread"][-1],
            {
                "id": 2,
                "by": {"login": ALICE_PERSON.login, "name": ALICE_PERSON.name, "pic": ALICE_PERSON.pic},
                "at": AT,
                "text": "담당: @Bob Park",
                "ev": "assign",
            },
        )
        same = evolve_edit(
            OpenPin.from_record(line_record(assignee="agent")), edited(assignee="agent"), None, None, None, None
        )
        self.assertEqual(len(same.record["thread"]), 1)

    def test_new_fields_go_to_the_end_in_the_stores_order(self):
        """Fields already stored keep their position; file_rel, kind_req, edited_* follow in the old write order."""
        record = {"id": 1, "file": "/ms/main.tex", "lo": 4, "hi": 5, "note": "a", "rev": 0}
        out = evolve_edit(
            OpenPin.from_record(record),
            edited(note="b", kind_req="fix"),
            Located("/ms/main.tex", "main.tex"),
            None,
            (),
            None,
        ).record
        self.assertEqual(
            list(out), ["id", "file", "lo", "hi", "note", "rev", "file_rel", "kind_req", "edited_at", "edited_by"]
        )


class Helpers(unittest.TestCase):
    """The small rules the shell leans on."""

    def test_file_after_takes_a_line_places_file_and_keeps_file_rel(self):
        """Only a line re-placement changes the file the shell locates; file_rel always goes along."""
        record = line_record(file_rel="main.tex")
        place = LinePlace({"file": "/ms/b.tex", "name": "b.tex", "lo": 4, "hi": 5, "page": 1}, frozenset({"file"}))
        self.assertEqual(file_after(record, EditRequest(place=place)), {"file": "/ms/b.tex", "file_rel": "main.tex"})
        self.assertEqual(file_after(record, EditRequest(note="n")), {"file": "/ms/main.tex", "file_rel": "main.tex"})
        region = RegionPlace({"pdf": "/r.pdf", "name": "r.pdf", "kind": "region", "page": 1, "frac": [0, 0, 1, 1]})
        self.assertEqual(file_after({"pdf": "/r.pdf"}, EditRequest(place=region)), {"file": None, "file_rel": None})

    def test_assignment_text_names_the_agent_or_the_person(self):
        """The agent is "에이전트"; a person is @name, or @login when the name is unknown."""
        self.assertEqual(assignment_text(ASSIGNEE_AGENT, None), "담당: 에이전트")
        self.assertEqual(assignment_text("bob@example.com", "Bob Park"), "담당: @Bob Park")
        self.assertEqual(assignment_text("bob@example.com", None), "담당: @bob@example.com")

    def test_request_predicates(self):
        """reshapes() is what a closed pin refuses; sets_lines() is a lo/hi edit without a re-placement."""
        self.assertFalse(EditRequest(note="n", kind_req="fix", assignee="agent").reshapes())
        self.assertTrue(EditRequest(kind="env").reshapes())
        self.assertTrue(EditRequest(hi=3).sets_lines())
        self.assertFalse(
            EditRequest(
                hi=3,
                place=LinePlace({"file": "/ms/main.tex", "name": "main.tex", "lo": 4, "hi": 5, "page": 1}, frozenset()),
            ).sets_lines()
        )


class NewPins(unittest.TestCase):
    """The records of new pins, field for field in the order the store has always written them."""

    def test_add_request_rejects_invalid_local_values(self):
        """An internal add cannot bypass the note and field shapes guaranteed by the HTTP parser."""
        place = LinePlace({"file": "/ms/main.tex", "name": "main.tex", "lo": 4, "hi": 5, "page": 1}, frozenset())
        for changes in ({"note": 42}, {"note": "x" * 4001}, {"kind_req": "other"}, {"assignee": ""}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                AddRequest(place=place, **({"note": "valid"} | changes))

    def test_edit_request_rejects_invalid_local_values(self):
        """An internal edit cannot write a replacement note or other fields the boundary would reject."""
        for changes in (
            {"note": "x" * 4001},
            {"note_append": " "},
            {"note_append": "x" * 2001},
            {"lo": True},
            {"kind_req": "other"},
            {"assignee": ""},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                EditRequest(**changes)

    def test_no_request_takes_text_that_no_file_can_hold(self):
        """Half of a surrogate pair is no character: a store that wrote it would fail, or set the pin aside when it
        reads it back. A direct caller is refused as the request's parser refuses the body."""
        place = LinePlace({"file": "/ms/main.tex", "name": "main.tex", "lo": 4, "hi": 5, "page": 1}, frozenset())
        half = "a\ud800"
        for changes in ({"note": half}, {"assignee": half}, {"hints": (half,)}):
            with self.subTest(add=changes), self.assertRaises(ValueError):
                AddRequest(place=place, **({"note": "valid"} | changes))
        for changes in ({"note": half}, {"note_append": half}, {"kind": half}, {"assignee": half}, {"hints": (half,)}):
            with self.subTest(edit=changes), self.assertRaises(ValueError):
                EditRequest(**changes)

    def test_new_line_pin(self):
        """Location, kind default, note, at, id, author, kind_req, mentions, assignee, anchor, synced_at, pdf_build,
        doc, rev 0, then where the file is (file rewritten in place, file_rel last)."""
        place = LinePlace(
            {"file": "/ms/main.tex", "name": "main.tex", "lo": 4, "hi": 5, "page": 1}, frozenset({"file", "lo", "hi"})
        )
        request = AddRequest(place, "fix @Bob", "question", "bob@example.com")
        pin = new_line_pin(
            place,
            request,
            7,
            AT,
            {"login": "alice@example.com", "name": "Alice"},
            ["bob@example.com"],
            Anchoring({"head": "h"}, 0),
            "pages",
            "ms",
            Located("/ms2/main.tex", "main.tex"),
        )
        self.assertIsInstance(pin, OpenPin)
        self.assertEqual(
            list(pin.record),
            [
                "file",
                "name",
                "lo",
                "hi",
                "page",
                "kind",
                "note",
                "at",
                "id",
                "author",
                "kind_req",
                "mentions",
                "assignee",
                "anchor",
                "synced_at",
                "pdf_build",
                "doc",
                "rev",
                "file_rel",
            ],
        )
        self.assertEqual(
            (pin.record["file"], pin.record["kind"], pin.record["id"], pin.record["rev"]),
            ("/ms2/main.tex", "lines", 7, 0),
        )

    def test_new_line_pin_keeps_a_sent_build_and_kind_and_omits_empty_fields(self):
        """pdf_build the viewer sent wins over the current build; no kind_req, tags or assignee means no such fields."""
        place = LinePlace(
            {
                "file": "/ms/main.tex",
                "name": "main.tex",
                "lo": 4,
                "hi": 5,
                "page": 1,
                "kind": "env",
                "pdf_build": "pages-1",
            },
            frozenset(),
        )
        pin = new_line_pin(
            place, AddRequest(place, ""), 1, AT, {"login": "local"}, (), Anchoring({}, 0), "pages", "ms", None
        )
        self.assertEqual((pin.record["kind"], pin.record["pdf_build"]), ("env", "pages-1"))
        for absent in ("kind_req", "mentions", "assignee", "file_rel"):
            self.assertNotIn(absent, pin.record)

    def test_new_region_pin(self):
        """A region pin: region fields, note, at, id, author, kind_req, pdf_build, doc, rev 0, then mentions, assignee."""
        place = RegionPlace({"pdf": "/ms/r.pdf", "name": "r.pdf", "kind": "region", "page": 2, "frac": [0, 0, 1, 1]})
        request = AddRequest(place, "n", "fix", ASSIGNEE_AGENT)
        pin = new_region_pin(place, request, 9, AT, {"login": "local"}, ["bob@example.com"], "pages", "rv")
        self.assertEqual(
            list(pin.record),
            [
                "pdf",
                "name",
                "kind",
                "page",
                "frac",
                "note",
                "at",
                "id",
                "author",
                "kind_req",
                "pdf_build",
                "doc",
                "rev",
                "mentions",
                "assignee",
            ],
        )


class FigurePlaces(unittest.TestCase):
    """A figure pin's place carries an el; a malformed one is refused; a re-placement replaces or drops it."""

    EL = {
        "id": "B2/calendar/m07",
        "path": ["B2", "B2/calendar", "B2/calendar/m07"],
        "label": "7월",
        "part": "MonthCell",
    }
    LINE = {"file": "/ms/figs/src/B2_calendar.py", "name": "B2_calendar.py", "lo": 88, "hi": 95, "page": 1}
    REGION = {
        "pdf": "/ms/figs/out/figures.pdf",
        "name": "figures.pdf",
        "kind": "region",
        "page": 1,
        "frac": [0.1, 0.1, 0.2, 0.2],
    }
    # An el as an older or hand-written store may hold it: keys out of the canonical order, an integer frac, a key the
    # contract does not have and a null label (all of which PinElement.to_record would change).
    ODD_EL = {
        "path": ["B2", "B2/calendar", "B2/calendar/m07"],
        "frac": [0, 0, 1, 1],
        "future": {"b": [1, 2], "a": None},
        "id": "B2/calendar/m07",
        "label": None,
        "part": "MonthCell",
    }

    def test_line_and_region_places_keep_the_el(self):
        """A line place and a region place both carry an el and give it back as its record."""
        self.assertEqual(LinePlace({**self.LINE, "el": self.EL}, frozenset()).fields["el"], self.EL)
        self.assertEqual(RegionPlace({**self.REGION, "el": self.EL}).fields["el"], self.EL)

    def test_a_place_refuses_a_malformed_el(self):
        """An el the record check would call broken never gets into a place (ValueError)."""
        for bad in ("B2", {**self.EL, "id": ""}, {**self.EL, "path": "B2"}, {**self.EL, "label": 7}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    LinePlace({**self.LINE, "el": bad}, frozenset())
                with self.assertRaises(ValueError):
                    RegionPlace({**self.REGION, "el": bad})

    def test_a_place_refuses_an_el_whose_frac_cannot_be_written_as_json(self):
        """NaN, Infinity or an integer too large for a float in an el's frac (shapes the record check lets through)
        would be stored as invalid JSON or dropped silently: a place refuses them like a malformed el."""
        for frac in ([float("nan"), 0, 1, 1], [0, 0, float("inf"), 1], [0, 0, 10**400, 1]):
            with self.subTest(frac=frac):
                with self.assertRaises(ValueError):
                    LinePlace({**self.LINE, "el": {**self.EL, "frac": frac}}, frozenset())
                with self.assertRaises(ValueError):
                    RegionPlace({**self.REGION, "el": {**self.EL, "frac": frac}})

    def test_the_el_of_a_place_is_a_snapshot(self):
        """Changing the caller's el or an exposed record cannot change the validated place."""
        el = {**self.EL, "path": list(self.EL["path"])}
        place = LinePlace({**self.LINE, "el": el}, frozenset({"el"}))
        el["path"].append("x")
        place.fields["el"]["path"].append("y")
        self.assertEqual(place.fields["el"], self.EL)

    def test_a_place_gives_its_el_back_byte_for_byte(self):
        """A place validates its el but never rewrites it: key order, an integer frac, a key the contract does not have
        and a null label come out as they went in (the boundary's parse_el is what makes an el canonical)."""
        for place in (
            LinePlace({**self.LINE, "el": self.ODD_EL}, frozenset()),
            RegionPlace({**self.REGION, "el": self.ODD_EL}),
        ):
            with self.subTest(place=type(place).__name__):
                self.assertEqual(json.dumps(place.fields["el"]), json.dumps(self.ODD_EL))

    def test_the_el_of_a_place_is_a_deep_snapshot_of_its_unknown_keys(self):
        """The snapshot reaches a nested value under a key the contract does not have, in both directions."""
        el = json.loads(json.dumps(self.ODD_EL))
        place = LinePlace({**self.LINE, "el": el}, frozenset({"el"}))
        el["future"]["b"].append(3)
        place.fields["el"]["future"]["b"].append(4)
        self.assertEqual(json.dumps(place.fields["el"]), json.dumps(self.ODD_EL))

    def test_a_line_re_placement_replaces_or_drops_the_el(self):
        """A re-placement with an el writes it; one without drops the old el (it no longer describes the place)."""
        record = line_record(el=dict(self.EL), scope="el")
        with_el = LinePlace({**self.LINE, "el": {"id": "B2", "path": ["B2"]}}, frozenset({"file", "lo", "hi", "el"}))
        out = evolve_edit(
            OpenPin.from_record(record), edited(place=with_el, range_changed=True), None, None, None, None
        )
        self.assertEqual(out.record["el"], {"id": "B2", "path": ["B2"]})
        bare = LinePlace(dict(self.LINE), frozenset({"file", "lo", "hi"}))
        out = evolve_edit(OpenPin.from_record(record), edited(place=bare, range_changed=True), None, None, None, None)
        self.assertNotIn("el", out.record)

    def test_a_lines_edit_keeps_the_el(self):
        """Narrowing the lines of a figure pin keeps the element it names."""
        out = evolve_edit(
            OpenPin.from_record(line_record(el=dict(self.EL))),
            edited(lines=(4, 6), range_changed=True),
            None,
            None,
            None,
            None,
        )
        self.assertEqual(out.record["el"], self.EL)

    def test_an_edit_that_keeps_the_location_leaves_the_stored_el_byte_for_byte(self):
        """A note, a lo/hi range, a scope and a kind edit each keep an el that is not canonical exactly as stored - the
        key order, the integer frac, the unknown key and the null label."""
        pin = OpenPin.from_record(line_record(el=json.loads(json.dumps(self.ODD_EL))))
        for name, event in (
            ("note", edited(note="new")),
            ("range", edited(lines=(4, 6), range_changed=True)),
            ("scope", edited(scope="el")),
            ("kind", edited(kind="el:MonthCell")),
        ):
            with self.subTest(edit=name):
                out = evolve_edit(pin, event, None, None, None, None)
                self.assertEqual(json.dumps(out.record["el"]), json.dumps(self.ODD_EL))

    def test_a_region_re_placement_replaces_or_drops_the_el(self):
        """Like the quote: a region re-placed with an el writes it, without one drops it."""
        record = {
            "pdf": "/ms/figs/out/figures.pdf",
            "page": 1,
            "frac": [0, 0, 1, 1],
            "kind": "region",
            "el": dict(self.EL),
            "rev": 0,
        }
        out = evolve_edit(
            OpenPin.from_record(record), edited(place=RegionPlace(dict(self.REGION))), None, None, None, None
        )
        self.assertNotIn("el", out.record)
        placed = RegionPlace({**self.REGION, "el": {"id": "B2", "path": ["B2"]}})
        out = evolve_edit(OpenPin.from_record(record), edited(place=placed), None, None, None, None)
        self.assertEqual(out.record["el"], {"id": "B2", "path": ["B2"]})


if __name__ == "__main__":
    unittest.main()
