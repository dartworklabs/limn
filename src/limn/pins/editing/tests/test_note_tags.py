"""Whom a note calls outlives an edit of its other words: through the HTTP handler and the real pin and notice stores."""

from helpers import ps
from helpers_access import A_LOGIN, ALICE, B_LOGIN, BOB, C_LOGIN, CAROL, AccessBase


class StandingTags(AccessBase):
    """A question that calls people by @name stays with them until its words no longer call them."""

    def setUp(self):
        """Alice, Bob and Carol work here, and Alice asks the other two."""
        super().setUp()
        people = ((A_LOGIN, "Alice Kim"), (B_LOGIN, "Bob Park"), (C_LOGIN, "Carol Lee"))
        self.set_people([{"login": login, "name": name} for login, name in people])
        self.path = "/api/pins/%d" % self.asked("@Bob Park and @Carol Lee, is this so?")

    def asked(self, note, **more):
        """A question pin of Alice's with this note."""
        body = {"file": str(self.main), "lo": 4, "hi": 5, "note": note, "kind_req": "question", **more}
        code, answer = self.call("POST", "/api/pin", body, ALICE)
        self.assertEqual(code, 200, answer)
        return answer["id"]

    def edit(self, headers, **body):
        """The pin after an edit by this person at the revision they just read, as the list then shows it."""
        rev = self.call("GET", self.path)[1]["pin"]["rev"]
        code, answer = self.call("POST", self.path + "/edit", {"base_rev": rev, **body}, headers)
        self.assertEqual(code, 200, answer)
        return self.call("GET", self.path)[1]["pin"]

    def test_the_person_asked_may_add_to_the_note_and_is_still_asked(self):
        """Bob's own edit does not call himself, but Alice did: the pin stays his to answer - an agent would take it
        otherwise - and the next reply reaches him."""
        self.assertEqual(self.edit(BOB, note_append="I will look.")["addressed"], [B_LOGIN, C_LOGIN])
        self.call("POST", self.path + "/reply", {"text": "Thank you."}, ALICE)
        told = [event["to"] for event in ps.APP.notices.read()[0] if event["type"] == "replied"]
        self.assertEqual(told, [[B_LOGIN, C_LOGIN]])

    def test_a_tag_goes_with_its_words_and_one_of_ones_own_never_comes(self):
        """Bob takes his name out and writes it again: the first ends the call, the second does not make one."""
        self.assertEqual(self.edit(BOB, note="@Carol Lee, is this so?")["addressed"], [C_LOGIN])
        self.assertEqual(self.edit(BOB, note="@Bob Park and @Carol Lee, is this so?")["addressed"], [C_LOGIN])

    def test_a_name_that_two_people_share_keeps_the_one_who_was_picked(self):
        """The first word of a shared name calls the person picked from the list; an edit that picks nobody, an
        agent's, keeps that person."""
        self.set_people(
            [
                {"login": A_LOGIN, "name": "Alice Kim"},
                {"login": B_LOGIN, "name": "Bob Park"},
                {"login": C_LOGIN, "name": "Bob Lee"},
            ]
        )
        self.path = "/api/pins/%d" % self.asked("@Bob, is this so?", mentions=[C_LOGIN])
        self.assertEqual(self.edit(None, note_append="See the table.")["addressed"], [C_LOGIN])
        self.assertEqual(self.edit(CAROL, note_append="I see.")["addressed"], [C_LOGIN])
