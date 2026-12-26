"""limn.pins.mentions - the pure @-tag rules, driven directly with no server, no file and no clock.

The flows that use them (notices on add/edit/reply/reopen) run through the server in test_notifications.py,
test_reply.py and test_service.py; this file pins the rules themselves - including the note-mention cooldown of
v0.3.1 (issue #10 L3) - and the module's import boundary.

Run: uv run pytest -q src/limn/collaboration/tests/test_mentions.py
"""

import ast
import time
import unicodedata
import unittest
from pathlib import Path

from hypothesis import example, given, strategies as st

from limn.pins import mentions
from limn.pins.mentions import (
    NOTE_MENTION_COOLDOWN_S,
    NoteTags,
    addressed_to,
    fyi_mentions_to,
    mention_hits,
    mention_tokens,
    note_mention_targets,
    pin_mentions_all,
    resolve_mentions,
    tag_note,
    thread_round,
)
from limn.pins.model import ThreadEntry, parse_pin
from limn.security.people_store import known_people

from helpers_cpu import cpu_budget

MENTIONS_PY = Path(mentions.__file__)
PEOPLE = {
    "alice@example.com": {"login": "alice@example.com", "name": "Alice Kim"},
    "bob@example.com": {"login": "bob@example.com", "name": "Bob Park"},
    "bob.lee@example.com": {"login": "bob.lee@example.com", "name": "Bob Lee"},
    "seojun@example.com": {"login": "seojun@example.com", "name": "김서준"},
}
A, B, BL, S = "alice@example.com", "bob@example.com", "bob.lee@example.com", "seojun@example.com"


class ModuleBoundary(unittest.TestCase):
    """mentions.py is pure: it reaches no file, clock, process, network or server."""

    def test_imports_only_pure_modules(self):
        """Its imports are typing/collections helpers, limn.pins.editing.values (ASSIGNEE_AGENT), limn.pins.thread (the round
        scan), limn.pins.model (the pin and thread entry types it reads) and limn.platform.values (is_num) - nothing
        effectful."""
        tree = ast.parse(MENTIONS_PY.read_text(encoding="utf-8"))
        modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertLessEqual(
            modules,
            {
                "__future__",
                "collections",
                "collections.abc",
                "itertools",
                "typing",
                "unicodedata",
                "limn.pins.editing.values",
                "limn.pins.thread",
                "limn.pins.model",
                "limn.platform.values",
            },
        )

    def test_reads_no_server_global(self):
        """No run-argument object, current document or server helper is named in the module."""
        tree = ast.parse(MENTIONS_PY.read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertFalse(names & {"C", "cur_doc", "DOCS", "PIN_LOCK", "read_pins", "time", "is_agent"})


class Resolve(unittest.TestCase):
    """resolve_mentions()/mention_hits(): '@name' to logins, and the text that must not resolve."""

    def test_full_name_login_and_login_part_resolve(self):
        """A full name, a login and the part of a login before @ all name the same person."""
        self.assertEqual(resolve_mentions("@Bob Park @bob@example.com @alice", PEOPLE), [B, A])

    def test_a_shared_first_name_needs_a_hint(self):
        """'@Bob' matches two people: nobody without a hint, only the hinted one with it."""
        self.assertEqual(resolve_mentions("@Bob hi", PEOPLE), [])
        self.assertEqual(resolve_mentions("@Bob hi", PEOPLE, hints=[BL]), [BL])

    def test_email_like_and_glued_text_do_not_resolve(self):
        """'x@alice' (an address), '@Alicex' (a longer ASCII word) and '_@alice' are not tags."""
        self.assertEqual(resolve_mentions("mail x@alice and @Alicex and _@alice", PEOPLE), [])

    def test_a_korean_particle_after_the_name_is_fine(self):
        """'@김서준님' tags 김서준: the ASCII-word rule does not apply after a Korean name."""
        self.assertEqual(resolve_mentions("@김서준님 봐 주세요", PEOPLE), [S])

    def test_the_excluded_login_is_dropped(self):
        """A self-tag never resolves to the author (exclude)."""
        self.assertEqual(resolve_mentions("@Alice Kim @Bob Park", PEOPLE, exclude=A), [B])

    def test_a_name_counts_only_right_after_an_at_sign_that_begins_a_word(self):
        """A name written without '@' beside a tag, and an '@' inside a word, as in an address, tag nobody."""
        for text, tagged in (
            ("@Alice Kim, Bob Park", [A]),
            ("a@Bob Park", []),
            ("x.@Bob Park", []),
            ("(@Bob Park)", [B]),
        ):
            with self.subTest(text=text):
                self.assertEqual(mention_hits(text, PEOPLE), tagged)

    def test_a_name_ends_where_no_letter_of_its_own_script_follows(self):
        """A Latin letter, a digit or '_' after a Latin name makes another word. A Korean particle after it does not,
        nor does a Latin letter after a Korean name or after a name that ends in a mark."""
        people = {
            **PEOPLE,
            "rae@example.com": {"login": "rae@example.com", "name": "R.(Rae)"},
            "mix@example.com": {"login": "mix@example.com", "name": "J서준"},
        }
        for text, tagged in (
            ("@Bob Parker", []),
            ("@Bob Park2", []),
            ("@Bob Park_x", []),
            ("@Bob Park은", [B]),
            ("@Bob Park-x", [B]),
            ("@김서준a", [S]),
            ("@R.(Rae)a", ["rae@example.com"]),
            ("@J서준a", ["mix@example.com"]),
        ):
            with self.subTest(text=text):
                self.assertEqual(mention_hits(text, people), tagged)

    def test_the_longest_name_of_all_ends_there_too(self):
        """The letter after the longest name anybody has is read as after a shorter one."""
        people = {"local": {"login": "local", "name": "Alexandra"}}
        self.assertEqual(mention_hits("@Alexandra", people), ["local"])
        self.assertEqual(mention_hits("@Alexandras", people), [])

    def test_a_person_without_a_name_is_tagged_by_the_address(self):
        """No name or an empty one leaves the address and its part before '@'."""
        for name in (None, ""):
            with self.subTest(name=name):
                people = {"carol@example.com": {"login": "carol@example.com", "name": name}}
                self.assertEqual(resolve_mentions("@carol and @carol@example.com", people), ["carol@example.com"])
                self.assertEqual(resolve_mentions("@none", people), [])

    def test_hits_keep_repeats_and_resolve_deduplicates(self):
        """mention_hits counts every occurrence; resolve_mentions keeps first-seen order without repeats."""
        self.assertEqual(mention_hits("@Bob Park @Alice Kim @Bob Park", PEOPLE), [B, A, B])
        self.assertEqual(resolve_mentions("@Bob Park @Alice Kim @Bob Park", PEOPLE), [B, A])

    @given(st.text(st.characters(codec="utf-8", exclude_characters="@")))
    @example("İstanbul")
    def test_text_before_a_tag_never_hides_it(self, before):
        """Whatever a note says before a space and '@Alice Kim', the tag names Alice - also after a letter whose lower
        case is longer than itself (Turkish 'İ' becomes two characters), which must not shift where the tag is read."""
        self.assertEqual(resolve_mentions(before + " @Alice Kim", PEOPLE), [A])

    def test_a_letter_right_after_the_longest_candidate_still_makes_another_word(self):
        """'@Alexandrab' is not Alexandra, though no candidate is longer than that name: the letter after a name is
        always looked at."""
        people = {"qq@x.io": {"login": "qq@x.io", "name": "Alexandra"}}
        self.assertEqual(resolve_mentions("@Alexandrab", people), [])
        self.assertEqual(resolve_mentions("@Alexandra b", people), ["qq@x.io"])

    def test_a_long_text_full_of_at_signs_is_read_in_time_in_proportion_to_its_length(self):
        """200,000 '@' signs, a fifth of what one request may carry, are read quickly: each one looks at no more text
        than the longest candidate needs, not at everything after it."""
        started = time.process_time()  # a busy machine lengthens the wait, not the work
        self.assertEqual(mention_hits("@" * 200_000, PEOPLE), [])
        self.assertLess(time.process_time() - started, cpu_budget(1.2))

    def test_a_name_and_its_tag_match_however_their_letters_are_composed(self):
        """macOS hands out some Hangul and accented letters decomposed (NFD: a copied file name, a shell argument). A
        tag in one form names the person stored in the other, and a decomposed text reads as the same composed one:
        'é@alice' is no tag, and 김서주 is not the start of 김서준."""

        def nfd(text):
            """text with every letter decomposed."""
            return unicodedata.normalize("NFD", text)

        stored = [{"login": S, "name": nfd("김서준")}, {"login": A, "name": "Élodie Martin"}]
        people = known_people(stored, [], lambda _: False)
        for text in ("@김서준님 확인", nfd("@김서준님 확인"), "@Élodie 확인", nfd("@élodie martin")):
            with self.subTest(text=ascii(text)):
                self.assertEqual(len(resolve_mentions(text, people)), 1)
        self.assertEqual(resolve_mentions(nfd("é@alice"), PEOPLE), [])
        other = {S: {"login": S, "name": "김서주"}}
        self.assertEqual(resolve_mentions(nfd("@김서준"), other), [])

    def test_no_people_or_no_at_sign_resolves_nothing(self):
        """Without candidates or without '@' there is nothing to resolve."""
        self.assertEqual(mention_hits("@Bob Park", {}), [])
        self.assertEqual(mention_hits("Bob Park", PEOPLE), [])

    def test_tokens_are_longest_first(self):
        """'bob park' is tried before 'bob', so the full name wins over the shared first word."""
        toks = [t for t, _ in mention_tokens(PEOPLE)]
        self.assertLess(toks.index("bob park"), toks.index("bob"))
        self.assertEqual(dict(mention_tokens(PEOPLE))["bob"], {B, BL})


class Addressed(unittest.TestCase):
    """addressed_to()/fyi_mentions_to()/pin_mentions_all() over a pin and its thread rounds."""

    def test_a_question_pin_addresses_its_round_and_a_fix_pin_only_informs(self):
        """A question's tags are asked; a fix pin's tags are FYI."""
        q = parse_pin({"kind_req": "question", "mentions": [B]})
        self.assertEqual((addressed_to(q), fyi_mentions_to(q)), ([B], []))
        f = parse_pin({"kind_req": "fix", "mentions": [B]})
        self.assertEqual((addressed_to(f), fyi_mentions_to(f)), ([], [B]))

    def test_an_assignee_is_addressed_and_the_other_tags_are_fyi(self):
        """A person assignee is asked, every other tag informed; the agent assignee asks nobody."""
        r = parse_pin({"assignee": B, "mentions": [B, BL]})
        self.assertEqual((addressed_to(r), fyi_mentions_to(r)), ([B], [BL]))
        agent = parse_pin({"assignee": "agent", "mentions": [B]})
        self.assertEqual((addressed_to(agent), fyi_mentions_to(agent)), ([], [B]))

    def test_legacy_duplicate_note_tags_keep_order_while_thread_tags_append_once(self):
        """A stored duplicate in the note remains visible; repeated thread tags do not add more recipients."""
        pin = parse_pin(
            {
                "kind_req": "question",
                "mentions": [B, B],
                "thread": [
                    {"mentions": [B, BL, BL]},
                    {"mentions": [BL, A]},
                ],
            }
        )
        self.assertEqual(pin_mentions_all(pin), [B, B, BL, A])
        self.assertEqual(addressed_to(pin), [B, B, BL, A])

    def test_the_old_round_does_not_count_after_a_reopen(self):
        """A reply during review (before the reopen) is not part of the new round."""
        r = parse_pin(
            {
                "kind_req": "question",
                "mentions": [],
                "thread": [
                    {"ev": "close"},
                    {"text": "during review", "mentions": [BL]},
                    {"ev": "reopen", "mentions": [B]},
                ],
            }
        )
        self.assertEqual([e.record for e in thread_round(r.core.thread)], [{"ev": "reopen", "mentions": [B]}])
        self.assertEqual(addressed_to(r), [B])
        self.assertEqual(pin_mentions_all(r), [BL, B])

    def test_under_review_the_round_is_everything_after_the_close(self):
        """Closed and not reopened: the posts after the last close; never closed: the whole thread."""
        th = [ThreadEntry.from_record(e) for e in ({"text": "a"}, {"ev": "close"}, {"text": "b"})]
        self.assertEqual(thread_round(th), [th[2]])
        self.assertEqual(thread_round(th[:1]), th[:1])
        self.assertEqual(thread_round(None), [])


class NoteTagging(unittest.TestCase):
    """tag_note(): the note's tags and who this save newly tags (before the cooldown)."""

    def test_a_new_pin_tags_everyone_in_its_note(self):
        """Against an empty old note, every resolved tag is new, in first-seen order."""
        self.assertEqual(tag_note("@Bob Park @Alice Kim", "", PEOPLE, None, None), NoteTags((B, A), [B, A]))

    def test_a_typo_fix_tags_nobody_new_and_a_second_tag_does(self):
        """Only a person whose '@name' now occurs more often than before is newly tagged."""
        self.assertEqual(tag_note("@Bob Park fix this!", "@Bob Park fix this", PEOPLE, None, None), NoteTags((B,), []))
        self.assertEqual(tag_note("@Bob Park again @Bob Park", "@Bob Park", PEOPLE, None, None), NoteTags((B,), [B]))

    def test_someone_nobody_knows_any_more_stays_called_while_their_tag_stands(self):
        """Seojun was taken off the list and has acted on no pin: editing the rest of the note keeps the call, by any
        spelling of the name, and taking the tag out ends it."""
        left = {login: row for login, row in PEOPLE.items() if login != S}
        for tag in ("@김서준님,", "@seojun", "@seojun@example.com"):
            with self.subTest(tag=tag):
                before = "Ask %s about this, @Alice Kim." % tag
                self.assertEqual(tag_note(before + " And more.", before, left, None, BL, (S, A)), NoteTags((S, A), []))
                self.assertEqual(tag_note("Ask @Alice Kim.", before, left, None, BL, (S, A)), NoteTags((A,), []))

    def test_a_tag_of_someone_gone_calls_nobody_else_of_that_first_name(self):
        """The note called Bob Park by '@Bob' when two people had that name; with him off the list the word alone would
        name Bob Lee, whom nobody called. A tag that the edit adds is read as any other."""
        left = {login: row for login, row in PEOPLE.items() if login != B}
        self.assertEqual(tag_note("@Bob, shorten this", "@Bob, look", left, None, A, (B,)), NoteTags((B,), []))
        self.assertEqual(
            tag_note("@Bob, look @Bob Lee @seojun", "@Bob, look", left, None, A, (B,)), NoteTags((B, BL, S), [BL, S])
        )
        both = "@Bob, look with @nobody"  # a tag of nobody at all beside it changes nothing
        self.assertEqual(tag_note(both + " now", both, left, None, A, (B,)), NoteTags((B,), []))

    def test_a_tag_of_somebody_known_who_does_not_stand_is_not_taken_for_someone_gone(self):
        """Alice added her own '@Alice Kim', which called nobody, to a note that called Seojun. With Seojun off the list
        an edit by another person reads her tag as hers, and only the tag that names nobody now as Seojun's."""
        left = {login: row for login, row in PEOPLE.items() if login != S}
        for tag in ("@김서준님,", "@seojun"):
            with self.subTest(tag=tag):
                before = "Ask %s about this. @Alice Kim adds." % tag
                self.assertEqual(tag_note(before + " More.", before, left, None, BL, (S,)), NoteTags((S, A), []))
                self.assertEqual(tag_note("@Alice Kim adds.", before, left, None, BL, (S,)), NoteTags((A,), []))

    def test_each_tag_of_several_people_gone_is_its_own_persons(self):
        """Two people the note called are off the list. Taking one tag out ends that call and no other, whether the tags
        say their logins, the first name a login begins with or names that nobody knows any more."""
        left, carl = {A: PEOPLE[A]}, "carl.oh@example.com"
        for one, other in (("@Bob", "@Carl"), ("@김서준", "@Carl"), ("@김서준", "@오칼"), ("@bob", "@오칼")):
            first = S if one == "@김서준" else B
            both = "%s and %s look" % (one, other)
            with self.subTest(note=both):
                self.assertEqual(tag_note(both + ".", both, left, None, A, (first, carl)), NoteTags((first, carl), []))
                self.assertEqual(tag_note(one + " look", both, left, None, A, (first, carl)), NoteTags((first,), []))
                self.assertEqual(tag_note(other + " look", both, left, None, A, (first, carl)), NoteTags((carl,), []))

    def test_a_login_that_begins_with_another_tags_name_takes_only_its_own_tag(self):
        """Min Park's login is alice.min and 김서준's is bob.lee: with them off the list, '@Alice', which the writer said of
        herself, and '@Bob', which called Bob Park, are not theirs while '@Min' and '@김서준' stand there."""
        minp, note, left = "alice.min@example.com", "@Alice @Min", {A: PEOPLE[A], B: PEOPLE[B]}
        for text, called in ((note + ".", (A, minp)), ("@Alice", (A,)), ("@Min", (minp,))):
            with self.subTest(note=note, text=text):
                self.assertEqual(tag_note(text, note, left, None, B, (minp,)), NoteTags(called, []))
        note, left = "@Bob @김서준", {A: PEOPLE[A]}
        for text, called in ((note + ".", (B, BL)), ("@Bob", (B,)), ("@김서준", (BL,))):
            with self.subTest(note=note, text=text):
                self.assertEqual(tag_note(text, note, left, None, A, (B, BL)), NoteTags(called, []))

    def test_a_tag_that_never_called_anybody_is_not_taken_for_someone_gone(self):
        """Beside the tag of Bob, who is off the list, stand one that names two people and calls neither, one of nobody
        at all and the writer's own: whom the editor picks for the first is called, and each of the others is read as
        what it says."""
        first, second = "alex1@example.com", "alex2@example.com"
        left = {A: PEOPLE[A], first: {"name": "Alex One"}, second: {"name": "Alex Two"}}
        for note in ("@Alex", "@Alex @TODO"):
            with self.subTest(note=note):
                self.assertEqual(tag_note(note, note + " @Bob", left, [first], A, (B,)), NoteTags((first,), [first]))
        # Alex One is gone too, which leaves one Alex: nobody called him, nor by the writer's own tag.
        left = {A: PEOPLE[A], B: PEOPLE[B], second: {"name": "Alex Two"}}
        self.assertEqual(tag_note("@Alice", "@Alice @Alex", left, None, B, (first,)), NoteTags((A,), []))
        self.assertEqual(tag_note("@Alice @Alex.", "@Alice @Alex", left, None, B, (first,)), NoteTags((A, first), []))

    def test_two_people_of_one_first_name_keep_their_calls_whoever_of_them_is_gone(self):
        """'@Bob Park' reads as the first name once he is off the list, and Bob Lee has it too. Taking out Bob Lee's tag
        ends his call alone; with both off the list neither call ends while a Bob stands there."""
        note, one, both = "@Bob Park and @Bob Lee", {**PEOPLE}, {A: PEOPLE[A]}
        del one[B]
        for text, called in ((note + ".", (B, BL)), ("@Bob Park", (B,)), ("@Bob Lee", (BL,)), ("nobody", ())):
            with self.subTest(text=text):
                self.assertEqual(tag_note(text, note, one, None, A, (B, BL)), NoteTags(called, []))
        self.assertEqual(tag_note(note + ".", note, both, None, A, (B, BL)), NoteTags((B, BL), []))
        self.assertEqual(tag_note("nobody", note, both, None, A, (B, BL)), NoteTags((), []))

    def test_whom_the_editor_picks_takes_the_place_of_someone_gone(self):
        """'@Bob' called Bob Park, who is off the list. An editor who picks Bob Lee for it calls Bob Lee; one who picked
        him for a tag of his own beside it leaves '@Bob' as it was."""
        left = {login: row for login, row in PEOPLE.items() if login != B}
        self.assertEqual(tag_note("@Bob, look now", "@Bob, look", left, [BL], A, (B,)), NoteTags((BL,), [BL]))
        for people in (left, PEOPLE):  # the same while Bob Park is on the list
            self.assertEqual(
                tag_note("@Bob, look with @Bob Lee", "@Bob, look", people, [BL], A, (B,)), NoteTags((B, BL), [BL])
            )

    @given(
        names=st.permutations(["Bob Park", "Bob Lee", "Alex", "김서준", "Kim 서준"]),
        note=st.lists(
            st.sampled_from(
                ["@Bob", "@Bob Park", "@bob", "@bob.lee", "@p2@example.com", "@Alex", "@김서준님", "@Kim", "@TODO"]
            )
        ),
        picked=st.sets(st.integers(0, 4)),
        gone=st.sets(st.integers(0, 4)),
        writer=st.integers(0, 5),
        editor=st.integers(0, 5),
    )
    def test_an_edit_of_the_other_words_ends_no_call_whoever_is_gone(self, names, note, picked, gone, writer, editor):
        """Whatever a note's tags say and whoever of the people it called leaves the list: when its other words are edited
        everyone it called stays called, and nobody hears of it."""
        logins = ["bob", "bob.lee", "p2", "p3", "alex", "p5"]
        logins = [name + "@example.com" for name in logins]
        people = {login: {"name": name} for login, name in zip(logins, names, strict=False)}
        old = " ".join(note)
        hints = [logins[at] for at in sorted(picked)]
        called = tag_note(old, "", people, hints, logins[writer], ()).mentions
        left = {login: row for login, row in people.items() if login not in {logins[at] for at in gone}}
        after = tag_note(old + " please", old, left, None, logins[editor], called)
        self.assertLessEqual({*called}, {*after.mentions})
        self.assertEqual(after.notify, [])

    @given(
        called=st.lists(st.integers(0, 6), min_size=1, unique=True),
        gone=st.sets(st.integers(0, 6)),
        out=st.integers(0, 6),
        by_login=st.booleans(),
    )
    def test_taking_out_one_tag_ends_that_call_alone_whoever_is_gone(self, called, gone, out, by_login):
        """Of people whose first names differ, each called once: whoever of them left the list, an edit that takes out one
        tag ends the call of that person and nobody else's."""
        rows = [
            ("alice@example.com", "Alice Kim"),
            ("alice.min@example.com", "Min Park"),
            ("bob@example.com", "Bob Park"),
            ("bob.lee@example.com", "김서준"),
            ("dana1@example.com", "Dana Lee"),
            ("oh@example.com", "오칼"),
            ("p7@example.com", "Émile"),
        ]
        people = {login: {"name": name} for login, name in rows}
        tags = ["@" + (rows[at][0] if by_login and at % 2 else rows[at][1].split()[0]) for at in called]
        old, stays = " ".join(tags), [n for n, at in enumerate(called) if at != out]
        logins = [rows[at][0] for at in called]
        self.assertEqual(tag_note(old, "", people, None, None).mentions, tuple(logins))
        left = {login: row for at, (login, row) in enumerate(people.items()) if at not in gone}
        after = tag_note(" ".join(tags[n] for n in stays), old, left, None, None, logins)
        self.assertEqual(after, NoteTags(tuple(logins[n] for n in stays), []))

    def test_the_editor_is_never_tagged(self):
        """me is left out of both the mentions and the newly tagged."""
        self.assertEqual(tag_note("@Alice Kim @Bob Park", "", PEOPLE, None, A), NoteTags((B,), [B]))

    def test_a_name_two_people_share_is_whom_the_editor_picks_and_else_whom_it_called(self):
        """Whom the pin calls already is what the old note says and what the new one says where the editor picks nobody.
        One picked instead takes the place, and hears of it."""
        old, longer = "@Bob look", "@Bob look here"
        self.assertEqual(tag_note(longer, old, PEOPLE, None, A, [B]), NoteTags((B,), []))
        self.assertEqual(tag_note(longer, old, PEOPLE, [BL], A, [B]), NoteTags((BL,), [BL]))
        self.assertEqual(tag_note(longer, old, PEOPLE, [B, BL], A, [B]), NoteTags((BL, B), [BL]))
        self.assertEqual(tag_note(old + " @Bob", old, PEOPLE, None, A, [B]), NoteTags((B,), [B]))

    def test_a_shared_name_that_calls_somebody_already_is_not_read_as_a_shorter_one(self):
        """Two people are called 김서준 and a third 김서: a second '@김서준' tells the one the first stands for."""
        people = {
            "p1@example.com": {"name": "김서준"},
            "p2@example.com": {"name": "김서준"},
            "p3@example.com": {"name": "김서"},
        }
        self.assertEqual(
            tag_note("@김서준 확인. @김서준 다시", "@김서준 확인.", people, None, A, ["p1@example.com"]),
            NoteTags(("p1@example.com",), ["p1@example.com"]),
        )

    def test_the_cooldown_leaves_out_a_person_notified_moments_ago(self):
        """note_mention_targets drops a target the same editor's note notified about the same pin within the window."""
        recent = [{"type": "mention", "pin": 3, "to": [B], "by": {"login": A}, "ts": 100.0}]
        self.assertEqual(note_mention_targets([B, BL], recent, A, 3, 100.0 + NOTE_MENTION_COOLDOWN_S - 1), [BL])
        self.assertEqual(note_mention_targets([B], recent, A, 3, 100.0 + NOTE_MENTION_COOLDOWN_S), [B])
        self.assertEqual(note_mention_targets([B], recent, "someone-else", 3, 101.0), [B])
        self.assertEqual(note_mention_targets([B], [dict(recent[0], msg=1)], A, 3, 101.0), [B])  # a reply's mention
        self.assertEqual(note_mention_targets([B], [dict(recent[0], ts=True)], A, 3, 101.0), [B])  # not a number
        self.assertEqual(note_mention_targets([B], [dict(recent[0], by=None)], A, 3, 101.0), [B])  # by nobody
        self.assertEqual(note_mention_targets([B], [dict(recent[0], to=None)], A, 3, 101.0), [B])  # to nobody


class MentionsOnPins(unittest.TestCase):
    """resolve_mentions() on people records, and who a pin addresses (the current round only, question pins only)."""

    S = {"login": "bob@example.com", "name": "Bob Park"}

    W = {"login": "wendy@example.com", "name": "Wendy Kim"}

    def people(self, extra=()):
        d = {p["login"]: dict(p) for p in (self.S, self.W) + tuple(extra)}
        return d

    def test_resolve_mentions_rules(self):
        ppl = self.people(
            ({"login": "wlee@example.com", "name": "Wendy Lee"}, {"login": "sy@example.com", "name": "박서준"})
        )
        R = mentions.resolve_mentions
        self.assertEqual(R("@Bob Park 확인 부탁", ppl), [self.S["login"]])
        self.assertEqual(R("@bob park님 이거요", ppl), [self.S["login"]])  # case-insensitive, Korean particle attached
        self.assertEqual(R("@Bob 봐 주세요", ppl), [self.S["login"]])  # first word of the name (only one match)
        self.assertEqual(R("@Wendy 어때요", ppl), [])  # two candidates share the first word — ambiguous, don't resolve
        # resolved via the viewer's chosen hint
        self.assertEqual(R("@Wendy 어때요", ppl, [self.W["login"]]), [self.W["login"]])
        self.assertEqual(R("메일 bob@example.com 로", ppl), [])  # an email address is not a mention
        self.assertEqual(R("@Bobx", ppl), [])  # letters right after an English name = a different word
        self.assertEqual(R("@박서준님 @Wendy Kim @박서준", ppl), ["sy@example.com", self.W["login"]])
        self.assertEqual(R("@nobody", ppl), [])

    def test_addressed_counts_current_round_only_and_needs_question_kind(self):
        r = {
            "kind_req": "question",
            "mentions": [],
            "thread": [
                {"id": 1, "mentions": ["a"], "text": "", "at": "", "by": {}},
                {"id": 2, "ev": "close", "text": "", "at": "", "by": {}},
                {"id": 3, "ev": "reopen", "mentions": ["b"], "text": "", "at": "", "by": {}},
            ],
        }
        fix = parse_pin(dict(r, kind_req="fix"))
        r = parse_pin(r)
        self.assertEqual(mentions.addressed_to(r), ["b"])
        self.assertEqual(mentions.pin_mentions_all(r), ["a", "b"])
        self.assertEqual(mentions.fyi_mentions_to(r), [])  # a question pin isn't fyi — it's captured only as addressed
        self.assertEqual(mentions.addressed_to(fix), [])  # a fix-request pin isn't skipped even with an @-mention
        self.assertEqual(mentions.fyi_mentions_to(fix), ["b"])  # it's captured only as fyi instead


# ---------------------------------------------------------------- note-mention cooldown (v0.3.1, issue #10 L3): the decision


# The logins of the test identities (helpers_access.ALICE, BOB, CAROL).
A_LOGIN, B_LOGIN, C_LOGIN = "alice@example.com", "bob@example.com", "carol@example.com"


def note_ev(by, to, pin, ts, **extra):
    """An events.jsonl mention record as a note save writes it (no `msg`: it did not come from a thread post)."""
    return dict(
        {
            "type": "mention",
            "pin": pin,
            "doc": "main",
            "to": list(to),
            "by": {"login": by, "name": by},
            "seq": 1,
            "at": "2026-09-26 10:00:00",
            "ts": ts,
        },
        **extra,
    )


class NoteMentionCooldownRule(unittest.TestCase):
    """note_mention_targets() decides which newly tagged people a note save notifies, from the recent events and a clock
    reading passed in - no file, no clock of its own."""

    def targets(self, recent, now, added=(B_LOGIN,), by=A_LOGIN, pin=7):
        return note_mention_targets(list(added), recent, by, pin, now)

    def test_everyone_added_is_notified_when_there_is_no_recent_note_mention(self):
        """With an empty log every newly tagged person gets a mention, in the order given."""
        self.assertEqual(self.targets([], 1000.0, added=(B_LOGIN, C_LOGIN)), [B_LOGIN, C_LOGIN])

    def test_same_actor_target_and_pin_is_suppressed_within_the_window(self):
        """A note mention from the same actor to the same person about the same pin inside ten minutes suppresses the next."""
        recent = [note_ev(A_LOGIN, [B_LOGIN], 7, ts=1000.0)]
        self.assertEqual(self.targets(recent, 1000.0 + 1), [])
        self.assertEqual(self.targets(recent, 1000.0 + NOTE_MENTION_COOLDOWN_S - 0.001), [])

    def test_a_mention_is_sent_again_once_the_window_has_passed(self):
        """Exactly NOTE_MENTION_COOLDOWN_S (ten minutes) after the last sent note mention, the tag notifies again."""
        self.assertEqual(NOTE_MENTION_COOLDOWN_S, 600)
        recent = [note_ev(A_LOGIN, [B_LOGIN], 7, ts=1000.0)]
        self.assertEqual(self.targets(recent, 1000.0 + NOTE_MENTION_COOLDOWN_S), [B_LOGIN])

    def test_each_key_part_keeps_its_own_cooldown(self):
        """The key is (actor login, target login, pin id): changing any one of them is not suppressed."""
        recent = [note_ev(A_LOGIN, [B_LOGIN], 7, ts=1000.0)]
        self.assertEqual(self.targets(recent, 1001.0, by=C_LOGIN), [B_LOGIN])  # another actor
        self.assertEqual(self.targets(recent, 1001.0, pin=8), [B_LOGIN])  # another pin
        self.assertEqual(self.targets(recent, 1001.0, added=(B_LOGIN, C_LOGIN)), [C_LOGIN])  # another target

    def test_reply_and_reopen_mentions_never_start_a_note_cooldown(self):
        """Mentions from thread posts (they carry `msg`) and other event types do not count - replies notify every time."""
        recent = [
            note_ev(A_LOGIN, [B_LOGIN], 7, ts=1000.0, msg=3),
            dict(note_ev(A_LOGIN, [B_LOGIN], 7, ts=1000.0), type="assigned"),
            dict(note_ev(A_LOGIN, [B_LOGIN], 7, ts=1000.0), type="replied"),
        ]
        self.assertEqual(self.targets(recent, 1001.0), [B_LOGIN])

    def test_records_without_a_usable_time_or_far_from_now_are_ignored(self):
        """A record the rule cannot place in time (missing, non-numeric, boolean) or more than the window away from now on
        either side (the clock stepped back) suppresses nothing."""
        recent = [
            note_ev(A_LOGIN, [B_LOGIN], 7, ts=None),
            note_ev(A_LOGIN, [B_LOGIN], 7, ts="1000"),
            note_ev(A_LOGIN, [B_LOGIN], 7, ts=True),
            note_ev(A_LOGIN, [B_LOGIN], 7, ts=5000.0),
        ]
        self.assertEqual(self.targets(recent, 1001.0), [B_LOGIN])

    def test_a_record_rounded_just_past_now_still_counts(self):
        """events.jsonl stores ts rounded to milliseconds, so the previous mention may read as slightly after `now`."""
        self.assertEqual(self.targets([note_ev(A_LOGIN, [B_LOGIN], 7, ts=1001.0005)], 1001.0), [])


if __name__ == "__main__":
    unittest.main()
