"""The links of the list in a real browser: another Limn's line, its form, and what an owner may do to it.

Run: uv run pytest -q src/limn/home/tests/test_home_page_links.py
"""

from limn.home.tests.test_home_page import HANGUL, TOO_SMALL, TOO_WIDE, WIDTHS, HomeTestCase

from helpers_home import MARKUP_TITLE, every_state, link, paper

OWNED = {"readers": True, "remove": True}


class Links(HomeTestCase):
    """Another Limn on the list."""

    def line(self, page, name: str = "lab"):
        """A link's line."""
        return page.locator("[data-link='link-%s']" % name)

    def names(self, page) -> list[str]:
        """The titles of the lines, in order."""
        return page.locator(".row").evaluate_all("rows => rows.map(row => row.dataset.link || row.dataset.paper)")

    def form(self, **options):
        """The form of a new link, opened as an owner opens it."""
        page = self.open(**options)
        page.locator("#add-open, [data-key='blank/add']").locator("visible=true").click()
        page.locator("#add-link").click()
        self.expect(page.locator("#link")).to_be_visible()
        self.expect(page.locator("#link-readers")).to_be_visible()
        return page

    def test_a_link_stands_after_the_papers_and_opens_beside_the_page(self):
        self.stub.papers = [paper("heat-pump")]
        self.stub.links = [link("lab", title="Heat pump review", seen_by=2)]
        page = self.open()
        self.expect(self.line(page)).to_contain_text("lab.example.ts.net:18015")
        self.expect(self.line(page)).to_contain_text("2명만")
        self.assertEqual(self.names(page), ["heat-pump", "link-lab"])
        opens = self.line(page).locator("a")
        self.assertEqual(
            [opens.get_attribute(name) for name in ("href", "target", "rel")],
            ["https://lab.example.ts.net:18015/", "_blank", "noopener noreferrer"],
        )
        self.expect(self.line(page).locator(".drop")).to_have_count(0)  # for who may do nothing to it

    def test_a_home_of_links_alone_is_no_empty_one(self):
        self.stub.links = [link("lab")]
        page = self.open()
        self.expect(self.line(page)).to_be_visible()
        self.expect(page.locator("#blank")).to_be_hidden()
        self.expect(page.locator("#add-open")).to_be_visible()

    def test_the_search_finds_a_link_and_the_filter_of_reviews_leaves_it_out(self):
        self.stub.papers = [paper("heat-pump", review=1)]
        self.stub.links = [link("lab", title="Heat pump review")]
        page = self.open()
        page.locator("#find").fill("18015")
        self.expect(page.locator(".row")).to_have_count(1)
        self.assertEqual(self.names(page), ["link-lab"])
        page.locator("#find").fill("")
        page.locator("[data-filter=review]").click()
        self.expect(page.locator(".row")).to_have_count(1)
        self.assertEqual(self.names(page), ["heat-pump"])

    def test_an_address_a_browser_would_run_is_not_followed(self):
        self.stub.links = [link("lab", address="javascript:document.body.dataset.broken='yes'")]
        page = self.open()
        self.expect(page.locator("#link-state")).not_to_be_empty()
        self.expect(page.locator("[href^=javascript]")).to_have_count(0)

    def test_a_title_never_becomes_markup(self):
        self.stub.links = [link("lab", title=MARKUP_TITLE)]
        page = self.open()
        self.expect(self.line(page)).to_contain_text(MARKUP_TITLE)
        self.assertIsNone(page.evaluate("document.body.dataset.broken ?? null"))

    def test_an_owner_adds_one_for_the_people_they_choose(self):
        page = self.form()
        page.locator("#link-save").click()
        self.expect(page.locator("#link-address")).to_be_focused()
        page.locator("#link-address").fill(" https://lab.example.ts.net:18015/ ")
        page.locator("#link-save").click()
        self.expect(page.locator("#link-name")).to_be_focused()
        self.assertEqual(self.posted("/api/links/add"), [])
        page.locator("#link-name").fill("Heat pump review")
        page.locator("#link-choice input[type=radio]").nth(1).check()
        page.locator("#link-choice .ticks input").first.check()
        self.stub.on_post = lambda _path, _body: self.stub.links.append(link("lab", title="Heat pump review"))
        page.locator("#link-save").click()
        self.expect(page.locator("#link")).to_be_hidden()
        self.expect(self.line(page)).to_be_visible()
        readers = {"people": [], "groups": ["g1"]}
        self.assertEqual(
            self.posted("/api/links/add"),
            [{"title": "Heat pump review", "address": "https://lab.example.ts.net:18015/", "readers": readers}],
        )

    def test_a_refused_one_says_why_and_keeps_what_was_typed(self):
        refused = {"error": "이미 목록에 있는 주소입니다: x", "reason": "link_exists"}
        self.stub.instead["/api/links/add"] = (409, refused)
        page = self.form()
        page.locator("#link-address").fill("https://lab.example/")
        page.locator("#link-name").fill("Heat pump review")
        page.locator("#link-name").press("Enter")
        self.expect(page.locator("#link-trouble")).to_have_text(refused["error"])
        self.expect(page.locator("#link-address")).to_have_value("https://lab.example/")
        self.expect(page.locator("#link-save")).to_be_enabled()

    def test_an_editor_is_offered_papers_only(self):
        self.stub.home["can"]["access"] = False
        page = self.open()
        page.locator("[data-key='blank/add']").click()
        self.expect(page.locator("#add-title")).to_be_visible()
        self.expect(page.locator("#add-link")).to_be_hidden()

    def test_an_owner_chooses_who_sees_it_and_takes_it_off(self):
        self.stub.links = [link("lab", title="Heat pump review", can=OWNED)]
        self.stub.readers = {"readers": None}  # as a link's are answered
        page = self.open()
        page.locator("[data-key='link-lab/more']").click()
        page.locator("[data-key='link-lab/readers']").click()
        page.locator("#readers-choice input[type=radio]").nth(1).check()
        page.locator("#readers-save").click()
        self.expect(page.locator("#readers")).to_be_hidden()
        self.assertEqual(self.posted("/api/links/link-lab/readers"), [{"readers": {"people": [], "groups": []}}])
        page.locator("[data-key='link-lab/more']").click()
        page.locator("[data-key='link-lab/remove']").click()
        self.expect(page.locator("#ask-text")).to_contain_text("그대로 켜져 있고")
        self.stub.on_post = lambda _path, _body: self.stub.links.clear()
        page.locator("#ask-yes").click()
        self.expect(self.line(page)).to_have_count(0)
        self.assertEqual(self.posted("/api/links/link-lab/remove"), [{}])

    def test_it_fits_every_width_and_finger(self):
        self.stub.papers = every_state()[:2]
        self.stub.links = [
            link("lab", title="Heat pump review", can=OWNED, seen_by=2),
            link("far" * 15, title="긴이름" * 40),
        ]
        for width in WIDTHS:
            with self.subTest(width=width):
                page = self.form(width=width, has_touch=True)
                self.assertEqual(page.evaluate(TOO_WIDE), [])
                self.assertEqual(page.evaluate(TOO_SMALL), [])
                page.locator("#link-cancel").click()
                self.assertEqual(page.evaluate(TOO_WIDE), [])
                self.assertEqual(page.evaluate(TOO_SMALL), [])

    def test_nothing_korean_is_left_in_english(self):
        self.stub.links = [link("lab", can=OWNED)]
        self.stub.people["groups"] = []
        page = self.form(lang="en")
        for place in ("#link", "#home"):
            self.assertNotRegex(page.locator(place).inner_text(), HANGUL)
