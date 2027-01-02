"""What a paper follows at GitHub, in a real browser: a branch when it is added, another one later, and the repository of
what was a folder.

Run: uv run pytest -q src/limn/home/tests/test_home_page_follow.py
"""

from limn.home.tests.test_home_page import HANGUL, TOO_SMALL, TOO_WIDE, WIDTHS, HomeTestCase

from helpers_home import may, paper

DRAFT = "paper/first-draft"
SENT = {"commits": 0, "changed": [], "changed_count": 0, "new": [], "new_count": 0}
LACKING = {
    "commits": 2,
    "changed": ["main.tex"],
    "changed_count": 1,
    "new": ["figures/%d.pdf" % n for n in range(8)],
    "new_count": 8,
}


class Follow(HomeTestCase):
    """The branch of a paper."""

    def offered(self, unsent: object = None, branch: str = "main") -> None:
        """What GitHub has for the paper."""
        found = {"repository": "example/heat-pump", "branch": branch, "branches": ["main", DRAFT], "unsent": unsent}
        self.stub.instead["/api/papers/heat-pump/branches"] = (200, found)

    def form(self, name: str, **options):
        """The form, opened from the line's menu by the button of this name."""
        page = self.open(**options)
        page.locator("[data-key='heat-pump/more']").click()
        page.locator("[data-key='heat-pump/follow']").click()
        self.expect(page.locator("#follow-title")).to_have_text(name)
        self.expect(page.locator("#follow-form")).to_be_visible()
        return page

    def folder(self) -> None:
        """A folder's paper, as its owner sees it."""
        more = {"source": "folder", "repository": None, "branch": None, "folder": "/srv/papers/heat"}
        self.stub.papers = [paper("heat-pump", can=may("follow"), **more)]

    def test_a_branch_is_chosen_where_there_are_several(self):
        self.stub.manuscripts["branches"] = ["main", DRAFT]
        page = self.open()
        page.locator("#add-open, [data-key='blank/add']").locator("visible=true").click()
        page.locator("#add-places label").filter(has_text="bakery-queue").click()
        self.expect(page.locator("#add-branch")).to_have_value("main")
        self.stub.manuscripts["branch"] = DRAFT
        page.locator("#add-branch").select_option(DRAFT)
        self.expect(page.locator("#add-go")).to_be_enabled()
        self.assertEqual(self.posted("/api/sources/refresh")[-1], {"repository": 1, "branch": DRAFT})
        self.stub.papers = [paper("bakery-queue", state="connecting", step="fetch")]
        page.locator("#add-go").click()
        self.expect(page.locator("#add-progress")).to_be_visible()
        self.assertEqual(self.posted("/api/papers/add")[0]["branch"], DRAFT)

    def test_one_branch_is_no_choice(self):
        page = self.open()
        page.locator("#add-open, [data-key='blank/add']").locator("visible=true").click()
        page.locator("#add-places label").filter(has_text="bakery-queue").click()
        self.expect(page.locator("#add-go")).to_be_enabled()
        self.expect(page.locator("#add-branch-line")).to_be_hidden()

    def test_a_line_names_a_branch_that_is_not_the_usual_one(self):
        self.stub.papers = [paper("heat-pump", branch=DRAFT), paper("rust")]
        page = self.open()
        self.expect(page.locator("[data-paper=heat-pump] .meta")).to_contain_text(DRAFT)
        self.expect(page.locator("[data-paper=rust] .meta")).not_to_contain_text("main")

    def test_a_folder_comes_from_github_with_one_press(self):
        self.folder()
        self.offered(SENT, DRAFT)
        page = self.form("GitHub에서 받기")
        self.expect(page.locator("#follow-branch")).to_have_value(DRAFT)
        self.expect(page.locator("#follow-unsent")).to_be_empty()
        page.locator("#follow-save").click()
        self.expect(page.locator("#follow")).to_be_hidden()
        self.expect(page.locator("#toast")).not_to_be_empty()
        self.assertEqual(self.posted("/api/papers/heat-pump/follow"), [{"branch": DRAFT}])

    def test_what_github_lacks_is_shown_and_does_not_stop_it(self):
        self.folder()
        self.offered(LACKING)
        page = self.form("GitHub에서 받기")
        told = page.locator("#follow-unsent")
        for words in (
            "올리지 않은 커밋 2개",
            "커밋하지 않은 수정 1개",
            "main.tex",
            "GitHub에 없는 파일 8개",
            "그 밖에 3개",
        ):
            self.expect(told).to_contain_text(words)
        self.expect(page.locator("#follow-save")).to_be_enabled()

    def test_a_branch_never_sent_is_told(self):
        self.folder()
        self.offered({**SENT, "commits": None})
        page = self.form("GitHub에서 받기")
        self.expect(page.locator("#follow-unsent")).to_contain_text("이 폴더가 쓰는 브랜치는 GitHub에 없습니다")

    def test_the_same_branch_is_no_change(self):
        self.stub.papers = [paper("heat-pump", can=may("follow"))]
        self.offered()
        page = self.form("브랜치 바꾸기")
        self.expect(page.locator("#follow-save")).to_be_disabled()
        page.locator("#follow-branch").select_option(DRAFT)
        self.expect(page.locator("#follow-save")).to_be_enabled()

    def test_a_refusal_stays_in_the_form_and_the_focus_comes_back(self):
        self.stub.papers = [paper("heat-pump", can=may("follow"))]
        self.stub.instead["/api/papers/heat-pump/branches"] = (
            409,
            {"error": "토큰이 없습니다.", "reason": "token_missing"},
        )
        page = self.open()
        page.locator("[data-key='heat-pump/more']").click()
        page.locator("[data-key='heat-pump/follow']").click()
        self.expect(page.locator("#follow-trouble")).to_have_text("토큰이 없습니다.")
        self.expect(page.locator("#follow-save")).to_be_disabled()
        page.keyboard.press("Escape")
        self.expect(page.locator("[data-key='heat-pump/more']")).to_be_focused()

    def test_a_paper_that_is_fetched_says_so_in_place_of_what_was_wrong(self):
        wrong = {"reason": "diverged", "error": "이력이 바뀌었습니다.", "diverged": True}
        self.stub.papers = [paper("heat-pump", fetching=True, sync=wrong)]
        page = self.open()
        line = page.locator("[data-paper=heat-pump]")
        self.expect(line).to_contain_text("GitHub에서 받고 있습니다")
        self.expect(line).not_to_contain_text("이력이 바뀌었습니다")

    def test_it_fits_every_screen_in_both_languages(self):
        self.folder()
        self.offered({**LACKING, "changed": ["a-long-folder-name" * 8 + "/main.tex"]})
        for width in WIDTHS:
            page = self.form("GitHub에서 받기", width=width, has_touch=True)
            self.assertEqual(page.evaluate(TOO_WIDE), [])
            self.assertEqual(page.evaluate(TOO_SMALL), [])
        page = self.form("Get it from GitHub", lang="en")
        text = page.locator("#follow").inner_text()
        self.assertNotRegex(text, HANGUL)
