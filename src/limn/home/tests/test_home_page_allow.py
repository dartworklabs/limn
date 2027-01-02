"""The screen where a person lets an agent's program in, in a real browser against a small server that answers the home's
contract (tests/support/helpers_home.py). What the server makes of the question is tested in test_grants.py.

Run: uv run pytest -q src/limn/home/tests/test_home_page_allow.py
"""

from limn.home.tests.test_home_page import HANGUL, TOO_SMALL, TOO_WIDE, WIDTHS, HomeTestCase

QUESTION = "response_type=code&client_id=limn-x&state=a%26b"
ASKED = {"program": "Paper Desk", "returns_to": {"kind": "computer", "name": ""}}


class Allowing(HomeTestCase):
    """The question at /oauth/authorize, and what its two answers do."""

    def ask(self, asked: tuple[int, dict[str, object]] = (200, ASKED), **options):
        """The page as a program's browser window opens it, with the server's reading of the question."""
        self.stub.instead["/api/agents/asked"] = asked
        page = self.open(**options)
        self.stub.instead["/api/agents/allow"] = (200, {"go": self.address + "/p/back/?code=c"})
        page.goto(self.address + "/oauth/authorize?" + QUESTION)
        self.expect(page.locator("#allow-title")).to_be_focused()
        return page

    def test_it_says_who_asks_for_whom_and_sends_nothing_by_itself(self):
        page = self.ask()
        self.expect(page.locator("#allow-title")).to_have_text("“Paper Desk”의 연결을 허용할까요?")
        self.expect(page.locator("#allow-who")).to_contain_text("alice@example.com")
        self.expect(page.locator("#allow-back")).to_contain_text("이 컴퓨터의 에이전트로")
        self.expect(page.locator("#home")).to_be_hidden()
        self.assertEqual(self.posted("/api/agents/allow"), [])

    def test_each_answer_sends_the_question_as_it_came_and_goes_back(self):
        for name, allow in (("허용", True), ("취소", False)):
            with self.subTest(name):
                self.stub.posts.clear()
                page = self.ask()
                page.get_by_role("button", name=name, exact=True).click()
                page.wait_for_url("**/p/back/?code=c")
                self.assertEqual(self.posted("/api/agents/allow"), [{"request": QUESTION, "allow": allow}])

    def test_a_press_counts_only_after_a_moment_in_front(self):
        page = self.ask(clock=True)
        allow = page.locator("#allow-yes")
        self.expect(allow).to_be_disabled()
        page.clock.run_for(1100)
        self.expect(allow).to_be_enabled()
        page.evaluate("dispatchEvent(new Event('focus'))")
        self.expect(allow).to_be_disabled()
        page.clock.run_for(1100)
        self.expect(allow).to_be_enabled()

    def test_the_place_it_goes_back_to_is_named(self):
        for kind, name, said in (
            ("site", "antigravity.google", "antigravity.google 사이트로"),
            ("program", "cursor", "cursor 앱으로"),
        ):
            with self.subTest(kind):
                page = self.ask(
                    (200, {"program": "<b>x</b>", "returns_to": {"kind": kind, "name": name, "address": kind + "://x"}})
                )
                self.expect(page.locator("#allow-back")).to_contain_text(said)
                self.expect(page.locator("#allow-title")).to_contain_text("<b>x</b>")

    def test_a_question_that_is_refused_has_nothing_to_press(self):
        page = self.ask((400, {"error": "연결 요청이 올바르지 않습니다.", "reason": "bad_request"}))
        self.expect(page.locator("#allow-trouble")).to_have_text("연결 요청이 올바르지 않습니다.")
        self.expect(page.locator("#allow-yes")).to_be_hidden()
        self.expect(page.locator("#allow-question")).to_be_hidden()

    def test_an_answer_that_fails_can_be_given_again(self):
        page = self.ask()
        self.stub.instead["/api/agents/allow"] = (429, {"error": "잠시 뒤 다시 하세요.", "reason": "too_many"})
        page.locator("#allow-yes").click()
        self.expect(page.locator("#allow-trouble")).to_have_text("잠시 뒤 다시 하세요.")
        self.expect(page.locator("#allow-yes")).to_be_enabled()

    def test_it_fits_every_width_and_speaks_english(self):
        page = self.ask(lang="en", has_touch=True, is_mobile=True)
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 844})
            self.assertEqual(page.evaluate(TOO_WIDE), [], width)
            self.assertEqual(page.evaluate(TOO_SMALL), [], width)
        self.assertIsNone(HANGUL.search(page.locator("#allow").inner_text()))
