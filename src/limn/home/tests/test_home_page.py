"""The home page in a real browser against a small server that answers the home's contract (tests/support/helpers_home.py):
the list in every state a paper can be in, adding a paper, connecting an agent, and the page while the server is slow,
gone or refusing.

The page runs under its real, enforced Content-Security-Policy, so nothing here waits with Playwright's
wait_for_function() (helpers_csp). A test of what happens later runs the page's clock on (page.clock) and waits for nothing.

Run: uv run pytest -q src/limn/home/tests/test_home_page.py
"""

import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from helpers_browser import ChromiumTestCase
from helpers_home import (
    LONG_TITLE,
    MARKUP_TITLE,
    Stub,
    StubServer,
    every_state,
    may,
    paper,
    person,
    stamp,
    wait_for,
)  # fmt: skip

WIDTHS = (320, 344, 390, 673, 768, 1024, 1440)
HANGUL = re.compile("[가-힣]")

# The page is no wider than its window, and no control hangs outside it; the names of those that do.
TOO_WIDE = """() => {
  const wide = document.scrollingElement.scrollWidth > innerWidth ? ['page'] : [];
  for (const open of document.querySelectorAll('dialog[open]')) if (open.scrollWidth > open.clientWidth) wide.push('#' + open.id);
  for (const one of document.querySelectorAll('button, a, input, select, h1, h2, p, li, code')) {
    const at = one.getBoundingClientRect();
    if (one.checkVisibility() && at.width > 1 && (at.left < -0.5 || at.right > innerWidth + 0.5)) wide.push(one.outerHTML.slice(0, 80));
  }
  return wide;
}"""
# Controls on the screen smaller than 44 by 44 px; a radio button counts as the line it stands on.
TOO_SMALL = """() => [...document.querySelectorAll('button, a, input, select')].filter(one => one.checkVisibility()).map(one => {
  const line = one.closest('.opt') || (one.closest('.row-title') ? one.closest('.row') : one), at = line.getBoundingClientRect();
  return at.width < 44 || at.height < 40 || (at.height < 44 && !one.closest('.seg')) ? line.outerHTML.slice(0, 90) + ' ' + at.width + 'x' + at.height : '';
}).filter(Boolean)"""


class HomeTestCase(ChromiumTestCase):
    """Opens the home page on a stub of its own; closes both after the test."""

    def setUp(self):
        from playwright.sync_api import expect

        self.expect = expect
        self.stub = Stub()

    def open(self, *, lang: str = "ko", width: int = 1024, height: int = 800, clock: bool = False, **options):
        """The page on self.stub, for a browser of this language; with clock, its time moves only as the test says."""
        server = StubServer(self.stub)
        server.__enter__()
        self.addCleanup(server.__exit__)
        self.address = server.address
        context = self.browser.new_context(
            locale={"ko": "ko-KR", "en": "en-US"}[lang], viewport={"width": width, "height": height}, **options
        )
        self.addCleanup(context.close)
        page = context.new_page()
        self.broken: list[str] = []
        page.on("pageerror", lambda error: self.broken.append(str(error)))
        self.addCleanup(lambda: self.assertEqual(self.broken, []))
        if clock:
            page.clock.install()
        page.goto(server.address)
        return page

    def looked(self, page, path: str = "/api/papers", *, times: int = 1, doing: Callable[[], object]) -> None:
        """Do something and wait until the page has asked path so many times more."""
        before = self.stub.reads.count(path)
        doing()
        wait_for(lambda: self.stub.reads.count(path) >= before + times)

    def posted(self, path: str) -> list[dict[str, object]]:
        """The bodies posted to path so far."""
        return [body for asked, body in self.stub.posts if asked == path]

    def row(self, page, name: str):
        """A paper's line."""
        return page.locator("[data-paper='%s']" % name)


class TheList(HomeTestCase):
    """Every paper of the server, each in its state."""

    def setUp(self):
        super().setUp()
        self.stub.papers = every_state()

    def test_each_state_says_what_it_is_and_what_can_be_done(self):
        page = self.open()
        expected = {
            "heat-pump": ("확인할 것 2", "열린 핀 3", "12분 전 · Alice", "example/heat-pump"),
            "fresh": ("저장소 가져오기", "PDF 만들기", "문장과 원고 줄 연결"),
            "broken": ("GitHub에서 저장소를 받지 못했습니다.", "다시 시도", "빼기"),
            "halted": ("논문 서버가 10분 안에 다섯 번 꺼졌습니다.", "다시 시작"),
            "silent": ("지금 불러오지 못했습니다",),
            "older": ("PDF를 만들지 못해 이전 PDF를 보여 줍니다", "열린 핀 1", "어제"),
            "forked": ("원격의 이력이 바뀌어 새 내용을 받을 수 없습니다.", "다시 받기", "열린 핀 없음"),
            "markup": ("PDF를 만들고 있습니다",),
        }
        for name, texts in expected.items():
            for text in texts:
                self.expect(self.row(page, name)).to_contain_text(text)
        self.expect(self.row(page, "fresh").locator("[aria-current=step]")).to_have_text("PDF 만들기")
        self.expect(self.row(page, "fresh").locator("li.done")).to_have_count(1)
        for name in ("silent", "halted", "fresh"):  # numbers nobody knows are not shown as none
            self.expect(self.row(page, name)).not_to_contain_text("열린 핀")
        names = page.locator("[data-paper]").evaluate_all("rows => rows.map(row => row.dataset.paper)")
        self.assertEqual(names, [entry["id"] for entry in self.stub.papers])

    def test_only_a_paper_that_is_ready_opens(self):
        page = self.open()
        self.expect(self.row(page, "long")).to_be_visible()
        opens = page.locator(".row-title a").evaluate_all("links => links.map(link => link.getAttribute('href'))")
        self.assertEqual(
            opens,
            ["/p/%s/" % name for name in ("heat-pump", "old-window", "silent", "older", "forked", "markup", "long")],
        )
        self.row(page, "heat-pump").click(position={"x": 5, "y": 5})  # anywhere on the line
        page.wait_for_url("**/p/heat-pump/")

    def test_a_text_from_the_server_never_becomes_markup(self):
        self.stub.home["me"]["name"] = self.stub.home["me"]["login"] = MARKUP_TITLE
        page = self.open()
        self.expect(self.row(page, "markup").locator("h2")).to_have_text(MARKUP_TITLE)
        self.expect(self.row(page, "markup")).to_contain_text("<i>Bob</i>")
        page.locator("#account-open").click()
        self.expect(page.locator("#account-name")).to_have_text(MARKUP_TITLE)
        self.assertEqual(page.locator("main b:not(.counts b), main i:not(.cover i), img[src=x]").count(), 0)
        self.assertIsNone(page.evaluate("document.body.dataset.broken ?? null"))

    def test_the_first_page_is_shown_and_a_missing_one_drawn(self):
        self.stub.papers[1]["cover"] = "/p/old-window/none"  # answers a page, not a picture
        page = self.open()
        self.expect(self.row(page, "heat-pump").locator("img")).to_have_js_property("naturalWidth", 212)
        self.expect(self.row(page, "old-window").locator(".cover.drawn")).to_be_visible()

    def test_an_address_outside_the_papers_is_not_followed(self):
        for bad in ("javascript:alert(1)", "https://elsewhere.example/", "//elsewhere.example/", "/p/../api/"):
            self.stub.papers = [paper("one", url=bad)]
            page = self.open()
            self.expect(page.locator("#link-state")).to_have_text("서버에 연결하지 못했습니다. 다시 연결하고 있습니다.")
            self.assertEqual(page.locator("main a").count(), 0)

    def test_the_filter_keeps_the_papers_with_pins_to_check(self):
        page = self.open()
        self.expect(page.locator("#filter [data-filter=review]")).to_have_text(re.compile("내가 확인할 것 *3"))
        page.locator("#filter [data-filter=review]").click()
        self.expect(page.locator("[data-paper]")).to_have_count(2)
        self.expect(page.locator("#filter [data-filter=review]")).to_have_attribute("aria-pressed", "true")
        page.locator("#filter [data-filter=all]").click()
        self.expect(page.locator("[data-paper]")).to_have_count(len(self.stub.papers))

    def test_the_search_finds_a_title_and_a_repository(self):
        page = self.open()
        self.expect(page.locator("[data-paper]")).to_have_count(len(self.stub.papers))
        for typed, found in (("DEFROST", ["heat-pump"]), ("틈새바람", ["old-window"]), ("example/hal", ["halted"])):
            page.locator("#find").fill(typed)
            self.expect(page.locator("[data-paper]")).to_have_count(1)
            self.assertEqual(page.locator("[data-paper]").get_attribute("data-paper"), found[0])
        page.locator("#find").fill("nothing of the kind")
        self.expect(page.locator("#blank")).to_have_text("찾는 논문이 없습니다.")

    def test_removing_asks_first_and_says_the_pins_stay(self):
        self.stub.on_post = lambda path, body: self.stub.papers.pop(0)
        page = self.open()
        more = self.row(page, "heat-pump").locator("[data-key='heat-pump/more']")
        more.click()
        self.row(page, "heat-pump").get_by_role("button", name="빼기", exact=True).click()
        ask = page.get_by_role("alertdialog")
        self.expect(ask).to_contain_text("Defrost Cycles of Small Heat Pumps")
        self.expect(ask).to_contain_text("핀은 지우지 않습니다")
        self.expect(ask.get_by_role("button", name="취소")).to_be_focused()
        page.keyboard.press("Escape")
        self.expect(more).to_be_focused()
        self.assertEqual(self.stub.posts, [])
        more.click()
        self.row(page, "heat-pump").get_by_role("button", name="빼기", exact=True).click()
        ask.get_by_role("button", name="빼기").click()
        self.expect(self.row(page, "heat-pump")).to_have_count(0)
        self.assertEqual(self.stub.posts, [("/api/papers/heat-pump/remove", {})])
        self.expect(page.locator("#home-title")).to_be_focused()

    def test_each_action_asks_the_server_once(self):
        page = self.open()
        for name, action in (("broken", "retry"), ("halted", "restart"), ("forked", "refetch")):
            path = "/api/papers/%s/%s" % (name, action)
            held = self.stub.slow[path] = threading.Event()
            button = self.row(page, name).locator("[data-key='%s/%s']" % (name, action))
            button.dispatch_event("click")
            self.expect(button).to_be_disabled()
            button.dispatch_event("click")
            held.set()
            self.expect(button).to_be_enabled()
            self.assertEqual(self.posted(path), [{}])

    def test_an_action_that_fails_says_why_in_the_pages_language(self):
        self.stub.instead["/api/papers/broken/retry"] = (507, {"error": "디스크가 찼습니다.", "reason": "disk_full"})
        for lang, text in (("ko", "디스크가 찼습니다."), ("en", "disk")):
            page = self.open(lang=lang)
            self.row(page, "broken").locator("[data-key='broken/retry']").click()
            self.expect(page.locator("#toast")).to_contain_text(text)
            self.assertEqual(bool(HANGUL.search(page.locator("#toast").inner_text())), lang == "ko")

    def test_a_line_with_no_right_to_act_has_no_button(self):
        for entry in self.stub.papers:
            entry["can"] = may()
        self.stub.home["can"] = {"add": False, "access": False, "connect": False}
        self.stub.home["me"]["role"] = "viewer"
        page = self.open()
        self.expect(page.locator("[data-paper]")).to_have_count(len(self.stub.papers))
        self.assertEqual(page.locator("[data-paper] button").count(), 0)
        for name in ("#add-open", "#connect-open", "#people-open"):
            self.expect(page.locator(name)).to_be_hidden()
        page.locator("#account-open").click()
        self.expect(page.locator("#account-role")).to_have_text("보기 전용")

    def test_the_backup_is_told_at_the_foot(self):
        for backup, texts in (
            ({"at": stamp(minutes=0), "error": None, "same_disk": True}, ("핀 백업 오늘", "같은 디스크")),
            ({"at": None, "error": None, "same_disk": False}, ("아직 백업하지 않았습니다",)),
            (
                {"at": stamp(days=1), "error": "쓸 수 없습니다.", "same_disk": False},
                ("쓸 수 없습니다.", "마지막 핀 백업 어제"),
            ),
        ):
            self.stub.home["backup"] = backup
            page = self.open()
            for text in texts:
                self.expect(page.locator("#backup")).to_contain_text(text)


class LongPlaces(HomeTestCase):
    """Where a manuscript is, when that is far down in a folder of the server."""

    def test_a_deep_folder_is_named_by_its_end(self):
        self.stub.papers = [
            paper("deep", source="folder", repository=None, folder="/srv/data/group/papers/heat-pump"),
            paper("flat", source="folder", repository=None, folder="/srv/papers/dust"),
        ]
        page = self.open()
        self.expect(self.row(page, "deep").get_by_text("…/papers/heat-pump", exact=True)).to_be_visible()
        self.expect(self.row(page, "deep").get_by_title("/srv/data/group/papers/heat-pump")).to_be_visible()
        self.expect(self.row(page, "flat").get_by_text("/srv/papers/dust", exact=True)).to_be_visible()
        page.locator("#find").fill("data/group")
        self.expect(page.locator("[data-paper]")).to_have_count(1)


class AnotherZone(HomeTestCase):
    """A reader in another time zone than the server's."""

    def test_times_are_the_moments_they_were_whatever_zone_the_reader_is_in(self):
        self.stub.home["utc_offset"] = 540
        for zone in ("America/New_York", "Asia/Seoul"):
            now = datetime.now(timezone.utc)  # for each page anew: a busy machine takes a while for one
            seoul = (now + timedelta(hours=9) - timedelta(minutes=12)).strftime("%Y-%m-%d %H:%M:%S")
            self.stub.papers = [paper("heat-pump", updated=seoul)]
            self.stub.home["backup"] = {"at": seoul, "error": None, "same_disk": False}
            page = self.open(timezone_id=zone)
            self.expect(self.row(page, "heat-pump")).to_contain_text("12분 전")
            here = (now - timedelta(minutes=12)).astimezone(ZoneInfo(zone)).strftime("%H:%M")
            self.expect(page.locator("#backup")).to_contain_text(here)


class TheEmptyList(HomeTestCase):
    """A server without papers."""

    def test_who_may_add_is_offered_it_and_others_are_told_whom_to_ask(self):
        page = self.open()
        self.expect(page.locator("#blank")).to_contain_text("아직 논문이 없습니다")
        self.expect(page.locator("#tools")).to_be_hidden()
        page.locator("#blank").get_by_role("button", name="논문 추가").click()
        self.expect(page.locator("#add")).to_be_visible()
        self.stub.home["can"] = {"add": False, "access": False, "connect": False}
        page = self.open()
        self.expect(page.locator("#blank")).to_contain_text("소유자나 편집 권한이 있는 사람")
        self.expect(page.get_by_role("button", name="논문 추가")).to_have_count(0)


class KeepingUp(HomeTestCase):
    """The page follows the server by itself."""

    def setUp(self):
        super().setUp()
        self.stub.papers = [paper("paper-%d" % n, can=may("remove"), updated=stamp(days=40)) for n in range(12)]

    def looks_after(self, page, ms: int) -> bool:
        """Whether the page looks at the list within ms more of its own time."""
        before = self.stub.reads.count("/api/papers")
        page.clock.run_for(ms)
        page.evaluate("fetch('/api/agents')")  # what the page asked before has reached the server by this answer
        return self.stub.reads.count("/api/papers") > before

    def settled(self, page) -> None:
        """The list stands and the next look is set."""
        self.expect(page.locator("[data-paper]")).to_have_count(len(self.stub.papers))

    def test_it_looks_every_half_minute_and_every_five_seconds_while_one_is_on_its_way(self):
        page = self.open(clock=True)
        self.settled(page)
        self.assertFalse(self.looks_after(page, 20000))
        self.stub.papers[0]["building"] = True
        self.assertTrue(self.looks_after(page, 11000))
        self.expect(self.row(page, "paper-0")).to_contain_text("PDF를 만들고 있습니다")
        self.assertTrue(self.looks_after(page, 5500))

    def test_a_hidden_page_does_not_look_and_looks_at_once_when_shown(self):
        page = self.open(clock=True)
        self.settled(page)
        show = (
            "hidden => { Object.defineProperty(document, 'hidden', {get: () => hidden, configurable: true});"
            " document.dispatchEvent(new Event('visibilitychange')); }"
        )
        page.evaluate(show, True)
        self.assertFalse(self.looks_after(page, 120000))
        held = self.stub.slow["/api/papers"] = threading.Event()
        self.looked(page, doing=lambda: page.evaluate(show, False))
        page.evaluate(show, True)  # and hidden again in the middle of that look
        self.stub.papers[0]["review"] = 1
        held.set()
        self.expect(self.row(page, "paper-0")).to_contain_text("확인할 것 1")
        self.assertFalse(self.looks_after(page, 120000))

    def test_a_look_keeps_focus_place_and_typed_text(self):
        page = self.open(clock=True, height=500)
        self.settled(page)
        page.locator("#find").fill("paper")
        page.locator("[data-key='paper-7/more']").focus()
        page.evaluate("scrollTo(0, 400)")
        kept = page.locator("[data-paper=paper-3]").element_handle()
        self.stub.papers[7]["review"] = 4
        self.assertTrue(self.looks_after(page, 31000))
        self.expect(self.row(page, "paper-7")).to_contain_text("확인할 것 4")
        self.expect(page.locator("[data-key='paper-7/more']")).to_be_focused()
        self.assertEqual(page.evaluate("scrollY"), 400)
        self.assertEqual(page.locator("#find").input_value(), "paper")
        self.assertTrue(kept.evaluate("line => line.isConnected"), "a line that says the same is not drawn again")

    def test_an_open_menu_stays_open_through_a_look(self):
        page = self.open(clock=True)
        self.settled(page)
        page.locator("[data-key='paper-2/more']").click()
        self.stub.papers[2]["review"] = 1
        self.stub.papers[3]["review"] = 1
        self.assertTrue(self.looks_after(page, 31000))
        self.expect(self.row(page, "paper-3")).to_contain_text("확인할 것 1")
        self.expect(page.locator("[data-key='paper-2/remove']")).to_be_focused()
        page.keyboard.press("Escape")
        self.expect(self.row(page, "paper-2")).to_contain_text("확인할 것 1")

    def test_a_lost_server_is_one_line_that_goes_by_itself(self):
        page = self.open(clock=True)
        self.settled(page)
        for gone in ("drop", (502, {"error": "x", "reason": "x"})):
            self.stub.instead["/api/papers"] = gone
            self.assertTrue(self.looks_after(page, 31000))
            self.expect(page.locator("#link-state")).to_contain_text("서버에 연결하지 못했습니다")
            self.settled(page)
            self.stub.instead.clear()
            self.assertTrue(self.looks_after(page, 5500))
            self.expect(page.locator("#link-state")).to_be_empty()

    def test_a_slow_server_says_it_is_loading_and_is_not_asked_twice(self):
        held = self.stub.slow["/api/papers"] = threading.Event()
        page = self.open(clock=True)
        self.expect(page.locator("#blank")).to_have_text("논문을 불러오고 있습니다.")
        page.clock.run_for(20000)
        self.assertEqual(self.stub.reads.count("/api/papers"), 1)
        held.set()
        self.settled(page)

    def test_someone_not_let_in_reads_why_and_can_try_again(self):
        for code, korean, english in (
            (403, "이 서버에 들어올 수 없습니다", re.compile("server")),
            (401, "누구인지 확인할 수 없습니다", re.compile("who|sign", re.I)),
        ):
            self.stub.instead["/api/home"] = (code, {"error": "명단에 없는 계정입니다.", "reason": "unheard_of"})
            page = self.open(lang="en")
            self.expect(page.locator("#refused-title")).to_have_text(english)
            self.assertNotRegex(page.locator("#refused").inner_text(), HANGUL)
            page = self.open()
            self.expect(page.locator("#refused-title")).to_have_text(korean)
            self.expect(page.locator("#refused-text")).to_have_text("명단에 없는 계정입니다.")
            self.expect(page.locator("#home")).to_be_hidden()
            self.stub.instead.clear()
            page.get_by_role("button", name="다시 시도").click()
            self.settled(page)
            self.expect(page.locator("#refused")).to_be_hidden()


class Adding(HomeTestCase):
    """The add screen, from a repository or a folder to the paper itself."""

    def setUp(self):
        super().setUp()
        self.stub.papers = [paper("heat-pump")]

    def add_page(self, **options):
        """The page with its add screen open and the places read."""
        page = self.open(**options)
        page.locator("#add-open").click()
        return page

    def choose(self, page, name: str) -> None:
        """Choose a repository or folder by the name on its line."""
        page.locator("#add-places label", has_text=name).click()

    def coming(self, **fields: object) -> None:
        """Have the server take the next add as a paper named new."""

        def take(path: str, body: dict[str, object]) -> None:
            if path == "/api/papers/add":
                self.stub.papers.append(paper("new", **{"state": "connecting", "step": "fetch", **fields}))

        self.stub.on_post = take

    def test_a_repository_goes_from_the_search_to_the_open_paper(self):
        self.coming(title="Queues at a Campus Bakery")
        page = self.add_page(clock=True)
        self.expect(page.locator("#add-find")).to_be_focused()
        self.expect(page.locator("#add-places label")).to_have_count(3)
        self.expect(page.locator("#add-places label", has_text="heat-pump")).to_contain_text("추가됨")
        self.expect(page.locator("#add-go")).to_be_disabled()
        for typed in (
            "bakery",
            "https://github.com/Example/Bakery-Queue.git",
            "github.com/example/bakery-queue/tree/main/paper",
            "git@github.com:example/bakery-queue.git",
        ):
            page.locator("#add-find").fill(typed)
            self.expect(page.locator("#add-places label")).to_have_count(1)
        self.choose(page, "bakery-queue")
        page.locator("#add-find").fill("snail")  # the chosen one stays in sight
        self.expect(page.locator("#add-places label")).to_have_count(2)
        self.expect(page.locator("input[value='paper/main.tex']")).to_be_checked()
        self.expect(page.locator("input[value='old/main.tex']")).to_be_disabled()
        self.expect(page.locator("#add-says")).to_contain_text("이 저장소의 파일도 모두 볼 수 있습니다")
        self.expect(page.locator("#add-says")).not_to_contain_text("전에 연결했다가")
        page.locator("label", has_text="paper/supplement.tex").click()
        self.expect(page.locator("#add-says")).to_contain_text("그때의 핀이 함께 돌아옵니다")
        self.assertEqual(self.posted("/api/sources/refresh")[-1], {"repository": 1})
        page.locator("#add-go").click()
        self.expect(page.locator("#add-progress-title")).to_be_focused()
        self.expect(page.locator("#add-progress [aria-current=step]")).to_have_text("저장소 가져오기")
        self.assertEqual(
            self.posted("/api/papers/add"),
            [{"source": "github", "repository": 1, "branch": "main", "main": "paper/supplement.tex", "readers": None}],
        )
        self.stub.papers[-1]["step"] = "link"
        page.clock.run_for(2500)
        self.expect(page.locator("#add-progress [aria-current=step]")).to_have_text("문장과 원고 줄 연결")
        self.expect(page.locator("#add-state")).to_have_text("3단계: 문장과 원고 줄 연결")
        self.stub.papers[-1].update(state="ready", step=None)
        page.clock.run_for(2500)
        page.wait_for_url("**/p/new/")
        page.go_back()
        self.expect(page.locator("[data-paper]")).to_have_count(2)
        self.expect(page.locator("#add")).to_be_hidden()

    def test_a_touch_screen_opens_it_without_the_keyboard(self):
        page = self.add_page(width=390, has_touch=True, is_mobile=True)
        self.expect(page.locator("#add-title")).to_be_focused()

    def test_a_folder_of_this_server(self):
        self.coming(source="folder", folder="/srv/papers/dust")
        self.stub.home["sources"] = {"github": False, "folders": True}
        page = self.add_page()
        self.expect(page.locator("#add-source")).to_be_hidden()
        self.choose(page, "/srv/papers/dust")
        self.expect(page.locator("#add-mains label")).to_have_count(2)
        self.expect(page.locator("#add-says")).to_contain_text("이 폴더의 파일도 모두 볼 수 있습니다")
        page.locator("#add-go").click()
        self.expect(page.locator("#add-progress [aria-current=step]")).to_have_text("폴더 읽기")
        self.assertEqual(
            self.posted("/api/papers/add"),
            [{"source": "folder", "folder": "/srv/papers/dust", "main": "main.tex", "readers": None}],
        )
        self.assertNotIn("/api/sources/github", self.stub.reads)

    def test_the_sources_are_offered_as_the_server_has_them(self):
        page = self.add_page()
        page.locator("[data-source=folder]").click()
        self.expect(page.locator("#add-places label")).to_have_count(2)
        self.stub.home["sources"] = {"github": False, "folders": False}
        page = self.add_page()
        for command in ("limn home github add <owner>", "limn home roots add <folder>"):
            self.expect(page.locator("#add-none")).to_contain_text(command)
        self.expect(page.locator("#add-choices")).to_be_hidden()
        self.stub.home["can"] = {**self.stub.home["can"], "access": False}  # an editor, who adds no folder
        page = self.add_page()
        self.expect(page.locator("#add-none")).to_contain_text("limn home github add <owner>")
        self.expect(page.locator("#add-none")).not_to_contain_text("폴더")

    def test_a_path_is_typed_when_the_manuscript_is_not_in_the_list(self):
        for found, truncated, says in (([], False, "원고를 찾지 못했습니다"), (None, True, "일부만 살펴봤습니다")):
            self.stub.posts.clear()
            self.stub.manuscripts["truncated"] = truncated
            if found is not None:
                kept, self.stub.manuscripts["manuscripts"] = self.stub.manuscripts["manuscripts"], found
            page = self.add_page()
            self.choose(page, "bakery-queue")
            self.expect(page.locator("#add-mains")).to_contain_text(says)
            typed = page.get_by_label("원고 파일의 경로")
            for bad in ("/etc/main.tex", "../main.tex", "a/../main.tex", "main.pdf", "~/main.tex", "a\\main.tex"):
                typed.fill(bad)
                self.expect(page.locator("#add-go")).to_be_disabled()
            self.coming()
            typed.fill("  draft/main.tex ")
            typed.press("Enter")
            self.expect(page.locator("#add-progress")).to_be_visible()
            self.assertEqual(self.posted("/api/papers/add")[0]["main"], "draft/main.tex")
            if found is not None:
                self.stub.manuscripts["manuscripts"] = kept

    def test_a_list_still_being_read_is_waited_for(self):
        self.stub.github.update(busy=True, checked=None, repositories=[])
        self.stub.manuscripts.update(busy=True, checked=None, manuscripts=[])
        page = self.add_page()
        self.expect(page.locator("#add-places")).to_have_text("불러오고 있습니다.")
        self.stub.github.update(
            busy=False,
            checked=stamp(),
            repositories=[{"id": 9, "name": "example/late", "pushed": None, "private": False, "added": 0}],
        )
        self.choose(page, "example/late")
        self.expect(page.locator("#add-mains")).to_have_text("원고를 찾고 있습니다.")
        self.stub.manuscripts.update(
            busy=False, checked=stamp(), manuscripts=[{"main": "a.typ", "title": None, "added": None, "former": None}]
        )
        self.expect(page.locator("input[value='a.typ']")).to_be_checked()

    def test_what_github_would_not_give_is_told(self):
        self.stub.github["problems"] = [{"error": "토큰의 기간이 끝났습니다.", "reason": "token_expired"}]
        page = self.add_page()
        self.expect(page.locator("#add-problems")).to_contain_text("토큰의 기간이 끝났습니다.")
        self.expect(page.locator("#add-places label")).to_have_count(3)
        self.stub.instead["/api/sources/github"] = "drop"
        page = self.add_page()
        self.expect(page.locator("#add-places")).to_contain_text("서버에 연결하지 못했습니다")
        self.stub.instead.clear()
        page.locator("#add-places").get_by_role("button", name="다시 시도").click()
        self.expect(page.locator("#add-places label")).to_have_count(3)

    def test_a_refused_add_says_why_and_keeps_the_choice(self):
        self.stub.instead["/api/papers/add"] = (409, {"error": "이미 추가한 원고입니다.", "reason": "already_added"})
        for lang in ("ko", "en"):
            page = self.add_page(lang=lang)
            self.choose(page, "bakery-queue")
            page.locator("#add-go").click()
            self.expect(page.get_by_role("alert").locator("visible=true")).not_to_be_empty()
            self.assertEqual(page.locator("#add-trouble").inner_text() == "이미 추가한 원고입니다.", lang == "ko")
            self.expect(page.locator("#add-go")).to_be_enabled()
            self.expect(page.locator("input[value='paper/main.tex']")).to_be_checked()

    def test_a_connection_that_fails_can_be_tried_again(self):
        self.coming(
            state="failed",
            step=None,
            reason="build_failed",
            error="PDF를 만들지 못했습니다.",
            can=may("retry", "remove"),
        )
        page = self.add_page()
        self.choose(page, "bakery-queue")
        page.locator("#add-go").click()
        self.expect(page.locator("#add-progress")).to_contain_text("PDF를 만들지 못했습니다.")
        self.stub.on_post = lambda path, body: self.stub.papers[-1].update(state="connecting", step="build")
        page.locator("#add-progress").get_by_role("button", name="다시 시도").click()
        self.expect(page.locator("#add-progress [aria-current=step]")).to_have_text("PDF 만들기")
        self.assertEqual(self.posted("/api/papers/new/retry"), [{}])

    def test_another_build_folder_is_chosen_where_the_pdf_did_not_build(self):
        failed = {"state": "failed", "reason": "build_failed", "error": "PDF를 만들지 못했습니다.", "can": may("retry")}
        self.stub.papers = [
            paper("deep", main="text/paper/main.tex", build_root="text/paper", **failed),
            paper("flat", main="main.tex", build_root=".", **failed),
            paper("several", build_root=None, **failed),
            paper("unfetched", **{**failed, "reason": "clone_failed"}),
        ]
        page = self.open()
        change = page.get_by_role("button", name="빌드 폴더 바꾸기")
        self.expect(change).to_have_count(1)
        change.click()
        asked = page.locator("#ask")
        self.expect(asked.get_by_role("radio")).to_have_count(3)
        self.expect(asked.get_by_role("radio", name="text/paper")).to_be_checked()
        asked.get_by_role("button", name="취소").click()
        self.assertEqual(self.posted("/api/papers/deep/retry"), [])
        change.click()
        asked.get_by_role("radio", name="전체").check()
        asked.get_by_role("button", name="이 폴더로 다시 시도").click()
        wait_for(lambda: self.posted("/api/papers/deep/retry") == [{"build_root": "."}])
        self.expect(asked).to_be_hidden()

    def test_closing_leaves_it_to_the_list_and_back_closes(self):
        self.coming()
        page = self.add_page()
        self.choose(page, "bakery-queue")
        page.locator("#add-go").click()
        page.get_by_role("button", name="목록으로").click()
        self.expect(page.locator("#add")).to_be_hidden()
        self.expect(self.row(page, "new")).to_contain_text("저장소 가져오기")
        self.expect(page.locator("#add-open")).to_be_focused()
        self.stub.papers[-1].update(state="ready", step=None)
        self.looked(page, doing=lambda: page.evaluate("dispatchEvent(new Event('online'))"))
        self.expect(self.row(page, "new")).to_contain_text("열린 핀 없음")  # it does not open by itself
        for close in (
            lambda: page.go_back(),
            lambda: page.keyboard.press("Escape"),
            lambda: page.locator("#add-back").click(),
        ):
            page.locator("#add-open").click()
            self.expect(page.locator("#add")).to_be_visible()
            close()
            self.expect(page.locator("#add")).to_be_hidden()
            self.assertEqual(page.url.rstrip("/"), self.address)

    def test_a_list_keeps_its_place_when_one_far_down_is_chosen(self):
        self.stub.github["repositories"] = [
            {"id": n + 1, "name": "example/r%02d" % n, "pushed": None, "private": False, "added": 0} for n in range(60)
        ]
        page = self.add_page()
        self.choose(page, "example/r40")
        self.expect(page.locator("input[value='41']")).to_be_checked()
        self.expect(page.locator("input[value='41']")).to_be_focused()
        self.assertGreater(page.locator("#add-places").evaluate("box => box.scrollTop"), 1000)


class Connecting(HomeTestCase):
    """The dialog that connects an agent."""

    def setUp(self):
        super().setUp()
        self.stub.papers = [paper("heat-pump")]
        self.stub.agents = [
            {
                "id": "a",
                "device": "laptop",
                "owner": "alice@example.com",
                "owner_name": "Alice",
                "created": stamp(hours=2),
                "mine": True,
            },
            {
                "id": "b",
                "device": "<b>lab</b>",
                "owner": "bob@example.com",
                "owner_name": "Bob",
                "created": stamp(days=3),
                "mine": False,
            },
        ]

    def connect_page(self, **options):
        """The page with the dialog open and its command there."""
        page = self.open(**options)
        page.locator("#connect-open").click()
        page.get_by_text("다른 방법").click()
        self.expect(page.locator("#connect-command")).to_contain_text("ABCDE-FGHJ1")
        return page

    def test_what_to_tell_the_agent_comes_first_and_costs_no_code(self):
        page = self.open(permissions=["clipboard-read", "clipboard-write"])
        page.locator("#connect-open").click()
        for name, text in (
            ("connect-words", "이 안내를 읽고 Limn에 연결해 줘: https://limn.example.ts.net/setup"),
            ("connect-mcp", "https://limn.example.ts.net/mcp"),
        ):
            self.expect(page.locator("#" + name)).to_have_text(text)
            page.locator("#%s-copy" % name).click()
            self.expect(page.locator("#connect .toast")).to_have_text("복사했습니다.")
            self.assertEqual(page.evaluate("navigator.clipboard.readText()"), text)
        self.expect(page.locator("#connect-command")).to_be_hidden()
        self.assertEqual(self.posted("/api/agents/code"), [])

    def test_an_agent_let_in_from_elsewhere_is_told_with_what_to_do_next(self):
        page = self.open(clock=True)
        page.locator("#connect-open").click()
        self.expect(page.locator(".agent-row")).to_have_count(2)
        self.expect(page.locator("#connect-done")).to_be_hidden()
        self.stub.agents.append(dict(self.stub.agents[0], id="c", device="Paper Desk"))
        page.clock.run_for(5500)
        self.expect(page.locator("#connect-done")).to_contain_text("Paper Desk: 연결됐습니다.")
        self.expect(page.locator("#connect-done")).to_contain_text("핀 확인해줘")

    def test_the_command_is_copied_as_it_stands(self):
        page = self.connect_page(permissions=["clipboard-read", "clipboard-write"])
        for how, end in (("스킬", "--code ABCDE-FGHJ1"), ("MCP", "--code ABCDE-FGHJ1 --mcp")):
            page.get_by_role("button", name=how, exact=True).click()
            command = page.locator("#connect-command").inner_text()
            self.assertTrue(command.startswith("uvx --from ") and command.endswith(end), command)
            page.locator("#connect-copy").click()
            self.expect(page.locator("#connect .toast")).to_have_text("복사했습니다.")
            self.assertEqual(page.evaluate("navigator.clipboard.readText()"), command)
        self.assertEqual(len(self.posted("/api/agents/code")), 1)

    def test_a_browser_without_the_clipboard_selects_it(self):
        page = self.connect_page()
        page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
        page.locator("#connect-copy").click()
        self.expect(page.locator("#connect .toast")).to_contain_text("직접 복사하세요")
        self.assertEqual(page.evaluate("getSelection().toString()"), page.locator("#connect-command").inner_text())

    def test_the_code_runs_out_and_a_new_one_is_given(self):
        page = self.connect_page(clock=True)
        self.expect(page.locator("#connect-left")).to_contain_text("10:00")
        page.clock.run_for(61000)
        self.expect(page.locator("#connect-left")).to_contain_text("8:59")
        page.clock.run_for(540000)
        self.expect(page.locator("#connect-left")).to_contain_text("시간이 지났습니다")
        self.expect(page.locator("#connect-copy")).to_be_disabled()
        page.get_by_role("button", name="새 코드").click()
        self.expect(page.locator("#connect-command")).to_contain_text("ABCDE-FGHJ2")
        self.expect(page.locator("#connect-copy")).to_be_enabled()

    def test_an_agent_that_connects_uses_the_code_up(self):
        page = self.connect_page(clock=True)
        self.expect(page.locator(".agent-row")).to_have_count(2)
        self.stub.agents.append(dict(self.stub.agents[0], id="c", device="desk"))
        page.clock.run_for(5500)
        self.expect(page.locator("#connect-done")).to_contain_text("desk: 연결됐습니다.")
        self.expect(page.locator("#connect-left")).to_have_text("이 코드는 이미 썼습니다.")
        self.expect(page.locator("#connect-copy")).to_be_disabled()

    def test_an_agent_is_cut_off_only_after_a_yes(self):
        self.stub.on_post = lambda path, body: self.stub.agents.pop(0) if path.endswith("/revoke") else None
        page = self.connect_page()
        self.expect(page.locator("#connect-agents")).to_contain_text("Bob")
        self.expect(page.locator("#connect-agents")).to_contain_text("<b>lab</b>")
        cut = page.get_by_role("button", name="laptop 연결 끊기")
        cut.click()
        self.expect(page.get_by_role("alertdialog")).to_contain_text("laptop")
        page.keyboard.press("Escape")
        self.expect(cut).to_be_focused()
        self.expect(page.locator("#connect")).to_be_visible()
        page.evaluate("fetch('/api/agents')")  # what the page asked before has reached the server by this answer
        self.assertEqual(self.posted("/api/agents/a/revoke"), [])
        cut.click()
        page.get_by_role("alertdialog").get_by_role("button", name="연결 끊기").click()
        self.expect(cut).to_have_count(0)
        self.assertEqual(self.posted("/api/agents/a/revoke"), [{}])
        self.expect(page.locator("#connect-agents")).to_contain_text("연결된 에이전트가 없습니다.")

    def test_a_refused_code_is_told(self):
        self.stub.instead["/api/agents/code"] = (429, {"error": "코드가 너무 많습니다.", "reason": "too_many_codes"})
        page = self.open()
        page.locator("#connect-open").click()
        page.get_by_text("다른 방법").click()
        self.expect(page.locator("#connect-trouble")).to_have_text("코드가 너무 많습니다.")
        self.expect(page.locator("#connect-copy")).to_be_disabled()

    def test_escape_closes_it_and_the_focus_returns(self):
        page = self.connect_page()
        page.keyboard.press("Escape")
        self.expect(page.locator("#connect")).to_be_hidden()
        self.expect(page.locator("#connect-open")).to_be_focused()

    def test_a_paper_whose_server_starts_is_no_trouble(self):
        self.stub.papers = [paper("opening", answering=False, starting=True)]
        page = self.open()
        line = page.locator('[data-paper="opening"]')
        self.expect(line.locator(".note")).to_have_text("논문을 여는 중입니다")
        self.expect(line.locator(".note.bad")).to_have_count(0)
        self.expect(line.get_by_role("button", name="다시 시작")).to_have_count(0)


class LanguageAndAccount(HomeTestCase):
    """The account panel, and the page in English."""

    def test_the_language_is_kept_where_the_viewer_keeps_it(self):
        self.stub.papers = [paper("heat-pump")]
        page = self.open()
        page.locator("#account-open").click()
        page.get_by_role("button", name="English").click()
        self.expect(page.locator("#home-title")).to_have_text("Papers")
        self.expect(page.get_by_role("button", name="English")).to_be_focused()
        self.assertEqual(page.evaluate("[localStorage.limnLang, document.documentElement.lang]"), ["en", "en"])
        page.get_by_role("button", name="한국어").click()
        self.expect(page.locator("#home-title")).to_have_text("논문")

    def test_no_korean_is_left_in_english(self):
        self.stub.papers = [entry for entry in every_state() if entry["id"] != "old-window"]
        self.stub.home["backup"] = {"at": stamp(days=1), "error": "쓸 수 없습니다.", "same_disk": True}
        self.stub.github["problems"] = [{"error": "토큰의 기간이 끝났습니다.", "reason": "token_expired"}]
        page = self.open(lang="en")
        self.expect(page.locator("[data-paper]")).to_have_count(len(self.stub.papers))
        words = (
            "() => [document.body.innerText, ...[...document.querySelectorAll('*')].flatMap(one =>"
            " ['aria-label', 'placeholder', 'title'].map(name => one.getAttribute(name) ?? ''))].join('\\n')"
        )

        def korean() -> set[str]:
            return {line for line in page.evaluate(words).split("\n") if HANGUL.search(line)} - {"한국어"}

        self.assertEqual(korean(), set())
        page.locator("#add-open").click()
        page.locator("#add-places label", has_text="bakery-queue").click()
        self.expect(page.locator("#add-mains label")).to_have_count(3)
        self.assertEqual(korean(), set())
        page.keyboard.press("Escape")
        page.locator("#connect-open").click()
        page.locator("#connect-other summary").click()
        self.expect(page.locator("#connect-copy")).to_be_enabled()
        self.assertEqual(korean(), set())
        page.keyboard.press("Escape")
        self.stub.people["groups"] = [{"id": "g", "name": "Team", "people": [], "papers": 1}]
        self.stub.readers = {"readers": {"people": [], "groups": ["g"]}, "shared": True, "unread": False}
        page.locator("#people-open").click()
        self.expect(page.locator("#people-list .agent-row")).to_have_count(4)
        self.assertEqual(korean(), set())
        for opener, sheet in (
            ("out/bob@example.com", "#ask"),
            ("ungroup/g", "#ask"),
            ("group/g", "#group"),
        ):
            page.locator("[data-key='%s']" % opener).click()
            self.expect(page.locator(sheet)).to_be_visible()
            self.assertEqual(korean(), set())
            page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        page.locator("[data-key='heat-pump/more']").click()
        page.locator("[data-key='heat-pump/readers']").click()
        self.expect(page.locator("#readers-shared")).to_be_visible()
        self.assertEqual(korean(), set())

    def test_the_panel_closes_by_escape_outside_and_leaving(self):
        page = self.open()
        opener, panel = page.locator("#account-open"), page.locator("#account")
        for close in (
            lambda: page.keyboard.press("Escape"),
            lambda: page.mouse.click(300, 600),
            lambda: page.locator("#connect-open").focus(),
            lambda: opener.click(),
        ):
            opener.click()
            self.expect(panel).to_be_visible()
            self.expect(opener).to_have_attribute("aria-expanded", "true")
            close()
            self.expect(panel).to_be_hidden()
            self.expect(opener).to_have_attribute("aria-expanded", "false")


class ThePeople(HomeTestCase):
    """Who is let in, the groups, and who sees a paper."""

    def setUp(self):
        super().setUp()
        self.stub.papers = [paper("heat-pump", seen_by=3, can=may("readers", "remove")), paper("snails")]

    def people_page(self, **options):
        """The page with the list of people open."""
        page = self.open(**options)
        page.locator("#people-open").click()
        self.expect(page.locator("#people-list .agent-row")).to_have_count(len(self.stub.people["people"]))
        return page

    def readers_page(self, **options):
        """The page with the form of who sees heat-pump open."""
        page = self.open(**options)
        page.locator("[data-key='heat-pump/more']").click()
        page.locator("[data-key='heat-pump/readers']").click()
        self.expect(page.locator("#readers-save")).to_be_enabled()
        return page

    def test_somebody_is_let_in_with_a_role(self):
        def take(path, body):
            if path == "/api/people/add":
                self.stub.people["people"].append(person(body["login"], body["role"]))

        self.stub.on_post = take
        page = self.people_page()
        self.expect(page.locator("#people-title")).to_be_focused()
        self.expect(page.locator("#people-near option")).to_have_attribute("value", "erin@example.com")
        self.expect(page.locator("#people-list .agent-row").first).to_contain_text("소유자")
        self.assertEqual(page.locator("#people-list .agent-row").first.locator("button, select").count(), 0)
        page.locator("#people-add").click()  # nothing typed yet
        self.expect(page.locator("#people-login")).to_be_focused()
        page.locator("#people-login").fill(" erin@example.com ")
        page.locator("#people-role").select_option("editor")
        page.locator("#people-login").press("Enter")
        self.expect(page.locator("#people-list .agent-row")).to_have_count(5)
        self.expect(page.locator("#people-login")).to_have_value("")
        self.assertEqual(self.stub.posts, [("/api/people/add", {"login": "erin@example.com", "role": "editor"})])

    def test_a_refusal_is_told_and_what_was_typed_stays(self):
        self.stub.instead["/api/people/add"] = (409, {"error": "이미 멤버입니다.", "reason": "already_member"})
        for lang, text in (("ko", "이미 멤버입니다."), ("en", "on the list already")):
            page = self.people_page(lang=lang)
            page.locator("#people-login").fill("bob@example.com")
            page.locator("#people-add").click()
            self.expect(page.locator("#people-trouble")).to_contain_text(text)
            self.expect(page.locator("#people-login")).to_have_value("bob@example.com")

    def test_a_role_that_is_refused_goes_back(self):
        self.stub.instead["/api/people/role"] = (409, {"error": "바꿀 수 없습니다.", "reason": "last_owner"})
        page = self.people_page()
        role = page.locator("[data-key='role/bob@example.com']")
        self.expect(role).to_have_value("editor")
        role.select_option("viewer")
        self.expect(page.locator("#people-trouble")).to_have_text("바꿀 수 없습니다.")
        self.expect(role).to_have_value("editor")
        self.assertEqual(self.posted("/api/people/role"), [{"login": "bob@example.com", "role": "viewer"}])

    def test_somebody_leaves_only_after_a_yes(self):
        self.stub.on_post = lambda path, body: self.stub.people["people"].pop(1)
        page = self.people_page()
        out = page.get_by_role("button", name="Bob 내보내기")
        out.click()
        self.expect(page.get_by_role("alertdialog")).to_contain_text("에이전트도 끊깁니다")
        page.keyboard.press("Escape")
        self.assertEqual(self.stub.posts, [])
        out.click()
        page.get_by_role("alertdialog").get_by_role("button", name="내보내기").click()
        self.expect(page.locator("#people-list .agent-row")).to_have_count(3)
        self.assertEqual(self.stub.posts, [("/api/people/remove", {"login": "bob@example.com"})])
        self.expect(page.locator("#people")).to_be_visible()

    def test_a_group_is_made_changed_and_taken_away(self):
        groups = self.stub.people["groups"]
        groups.clear()

        def take(path, body):
            if path == "/api/groups/add":
                groups.append({"id": "g2", "papers": 2, **body})
            elif path == "/api/groups/g2/change":
                groups[0].update(body)
            elif path == "/api/groups/g2/remove":
                groups.clear()

        self.stub.on_post = take
        page = self.people_page()
        self.expect(page.locator("#people-nogroup")).to_be_visible()
        page.locator("#group-add").click()
        self.expect(page.locator("#group-name")).to_be_focused()
        page.locator("#group-save").click()  # a group has a name
        self.expect(page.locator("#group-name")).to_be_focused()
        page.locator("#group-name").fill("난방팀")
        page.locator("[data-key='member/bob@example.com']").check()
        page.locator("#group-save").click()
        self.expect(page.locator("#group")).to_be_hidden()
        self.expect(page.locator("#people-groups")).to_contain_text("난방팀")
        self.expect(page.locator("#people-groups small")).to_have_text("Bob")
        page.get_by_role("button", name="난방팀 고치기").click()
        self.expect(page.locator("[data-key='member/bob@example.com']")).to_be_checked()
        page.locator("[data-key='member/bob@example.com']").uncheck()
        page.locator("[data-key='member/carol@example.com']").check()
        page.locator("#group-name").press("Enter")
        self.expect(page.locator("#people-groups small")).to_have_text("Carol")
        page.get_by_role("button", name="난방팀 지우기").click()
        self.expect(page.get_by_role("alertdialog")).to_contain_text("논문 2편")
        page.get_by_role("alertdialog").get_by_role("button", name="지우기").click()
        self.expect(page.locator("#people-nogroup")).to_be_visible()
        self.assertEqual(
            self.stub.posts,
            [
                ("/api/groups/add", {"name": "난방팀", "people": ["bob@example.com"]}),
                ("/api/groups/g2/change", {"name": "난방팀", "people": ["carol@example.com"]}),
                ("/api/groups/g2/remove", {}),
            ],
        )

    def test_a_group_s_name_that_is_taken_is_told_in_its_form(self):
        self.stub.instead["/api/groups/add"] = (409, {"error": "같은 이름의 그룹이 있습니다.", "reason": "name_taken"})
        page = self.people_page()
        page.locator("#group-add").click()
        page.locator("#group-name").fill("난방팀")
        page.locator("#group-save").click()
        self.expect(page.locator("#group-trouble")).to_have_text("같은 이름의 그룹이 있습니다.")
        self.expect(page.locator("#group")).to_be_visible()
        self.expect(page.locator("#people-trouble")).to_be_hidden()

    def test_a_list_that_cannot_be_read_says_so(self):
        self.stub.instead["/api/people"] = (503, {"error": "명단을 읽을 수 없습니다.", "reason": "people_unreadable"})
        page = self.open()
        page.locator("#people-open").click()
        self.expect(page.locator("#people-trouble")).to_have_text("명단을 읽을 수 없습니다.")
        self.expect(page.locator("#people-rest")).to_be_hidden()
        page.keyboard.press("Escape")
        page.locator("[data-key='heat-pump/more']").click()
        page.locator("[data-key='heat-pump/readers']").click()
        self.expect(page.locator("#readers-trouble")).to_have_text("명단을 읽을 수 없습니다.")
        self.expect(page.locator("#readers-save")).to_be_disabled()

    def test_the_address_of_the_people_opens_them_for_an_owner(self):
        page = self.open()
        page.goto(self.address + "/#people")
        self.expect(page.locator("#people")).to_be_visible()
        self.assertEqual(page.evaluate("location.hash"), "")
        self.stub.home["can"]["access"] = False
        page = self.open()
        page.goto("about:blank")
        page.goto(self.address + "/#people")
        self.expect(page.locator("[data-paper]")).to_have_count(2)
        self.expect(page.locator("#account-open")).to_be_visible()
        self.expect(page.locator("#people")).to_be_hidden()
        self.assertNotIn("/api/people", self.stub.reads[-3:])

    def test_a_paper_is_shown_to_chosen_people_only(self):
        page = self.readers_page()
        self.expect(self.row(page, "heat-pump")).to_contain_text("3명만")
        self.expect(self.row(page, "snails")).not_to_contain_text("명만")
        form = page.locator("#readers")
        self.expect(form.get_by_label("모두", exact=False).first).to_be_checked()
        self.expect(form.locator(".tick")).to_have_count(0)
        form.locator("label", has_text="고른 사람만").click()
        self.expect(form.locator("input[value=some]")).to_be_focused()
        owner = page.locator("[data-key='readers/person/alice@example.com']")
        self.expect(owner).to_be_checked()
        self.expect(owner).to_be_disabled()
        self.expect(form.locator(".tick").first).to_contain_text("Bob, Carol")
        bob = page.locator("[data-key='readers/person/bob@example.com']")
        self.expect(form.locator(".tick", has=bob)).to_contain_text("bob@example.com")
        form.locator("label", has_text="난방팀").click()
        self.expect(page.locator("[data-key='readers/group/g1']")).to_be_focused()
        self.expect(form.locator(".tick", has=bob)).to_contain_text("“난방팀” 그룹에 있어 볼 수 있습니다")
        self.expect(bob).not_to_be_checked()
        page.locator("[data-key='readers/person/dave@example.com']").check()
        page.locator("#readers-save").click()
        self.expect(form).to_be_hidden()
        self.expect(page.locator("#toast")).to_have_text("저장했습니다.")
        self.expect(page.locator("[data-key='heat-pump/more']")).to_be_focused()
        self.assertEqual(
            self.posted("/api/papers/heat-pump/readers"),
            [{"readers": {"people": ["dave@example.com"], "groups": ["g1"]}}],
        )

    def test_an_owner_is_told_of_a_folder_nobody_can_tell_the_repository_of(self):
        """Editors then find no repository to add, and do not know why."""
        self.stub.readers = {"readers": {"people": [], "groups": []}, "shared": False, "unread": True}
        page = self.readers_page()
        self.expect(page.locator("#readers-unread")).to_be_visible()
        self.expect(page.locator("#readers-shared")).to_be_hidden()

    def test_a_paper_is_opened_to_everybody_again(self):
        self.stub.readers = {"readers": {"people": ["bob@example.com"], "groups": []}, "shared": True, "unread": False}
        page = self.readers_page()
        self.expect(page.locator("#readers input[value=some]")).to_be_checked()
        self.expect(page.locator("[data-key='readers/person/bob@example.com']")).to_be_checked()
        self.expect(page.locator("#readers-shared")).to_contain_text("같은 파일을 쓰는 다른 논문")
        self.expect(page.locator("#readers-unread")).to_be_hidden()
        page.locator("#readers label", has_text="이 서버에 들어오는 사람 모두").click()
        page.locator("#readers-save").click()
        self.expect(page.locator("#readers")).to_be_hidden()
        self.assertEqual(self.posted("/api/papers/heat-pump/readers"), [{"readers": None}])

    def test_who_is_no_owner_cannot_leave_themselves_out(self):
        self.stub.home["me"].update(login="bob@example.com", name="Bob", role="editor")
        self.stub.readers["readers"] = {"people": ["bob@example.com"], "groups": []}
        page = self.readers_page()
        own = page.locator("[data-key='readers/person/bob@example.com']")
        self.expect(own).to_be_checked()
        self.expect(own).to_be_disabled()

    def test_a_choice_that_is_refused_stays_on_the_form(self):
        self.stub.instead["/api/papers/heat-pump/readers"] = (
            409,
            {"error": "없어진 그룹입니다.", "reason": "no_such_group"},
        )
        page = self.open()
        page.locator("[data-key='heat-pump/more']").click()
        page.locator("[data-key='heat-pump/readers']").click()
        self.expect(page.locator("#readers-trouble")).to_have_text("없어진 그룹입니다.")  # the reading itself
        page.locator("#readers-close").click()
        self.stub.instead.clear()
        page.locator("[data-key='heat-pump/more']").click()
        page.locator("[data-key='heat-pump/readers']").click()
        self.expect(page.locator("#readers-save")).to_be_enabled()
        page.locator("#readers label", has_text="고른 사람만").click()
        self.stub.instead["/api/papers/heat-pump/readers"] = (
            409,
            {"error": "없어진 그룹입니다.", "reason": "no_such_group"},
        )
        page.locator("#readers-save").click()
        self.expect(page.locator("#readers-trouble")).to_have_text("없어진 그룹입니다.")
        self.expect(page.locator("#readers input[value=some]")).to_be_checked()

    def test_a_new_paper_starts_with_what_the_server_proposes(self):
        self.stub.manuscripts["readers"] = {"people": ["bob@example.com"], "groups": []}
        self.stub.manuscripts["manuscripts"][1]["limited"] = True
        page = self.open()
        page.locator("#add-open").click()
        self.expect(page.locator("#add-readers")).to_be_hidden()
        page.locator("#add-places label", has_text="bakery-queue").click()
        self.expect(page.locator("[data-key='add-readers/person/bob@example.com']")).to_be_checked()
        page.locator("label", has_text="paper/supplement.tex").click()  # it comes back to those who saw it
        self.expect(page.locator("#add-says")).to_contain_text("볼 수 있는 사람도 그때 그대로")
        self.expect(page.locator("#add-readers")).to_be_hidden()
        page.locator("#add-go").click()
        wait_for(lambda: bool(self.posted("/api/papers/add")))
        self.assertNotIn("readers", self.posted("/api/papers/add")[0])
        page = self.open()
        page.locator("#add-open").click()
        page.locator("#add-places label", has_text="bakery-queue").click()
        page.locator("[data-key='add-readers/person/carol@example.com']").check()
        page.locator("#add-go").click()
        wait_for(lambda: len(self.posted("/api/papers/add")) == 2)
        self.assertEqual(
            self.posted("/api/papers/add")[1]["readers"],
            {"people": ["bob@example.com", "carol@example.com"], "groups": []},
        )

    def test_without_the_people_nothing_is_said_of_who_sees_it(self):
        """The server's own way holds then, which may be narrower than everybody."""
        self.stub.instead["/api/people"] = (503, {"error": "x", "reason": "readers_unusable"})
        page = self.open()
        page.locator("#add-open").click()
        page.locator("#add-places label", has_text="bakery-queue").click()
        self.expect(page.locator("#add-go")).to_be_enabled()
        self.expect(page.locator("#add-readers")).to_be_hidden()
        page.locator("#add-go").click()
        wait_for(lambda: bool(self.posted("/api/papers/add")))
        self.assertNotIn("readers", self.posted("/api/papers/add")[0])


class Shape(HomeTestCase):
    """The page's size on each device, its touch targets, its theme and its motion."""

    def setUp(self):
        super().setUp()
        self.stub.papers = every_state()
        self.stub.agents = [
            {
                "id": "a",
                "device": "d" * 60,
                "owner": "alice@example.com",
                "owner_name": "Alice",
                "created": stamp(),
                "mine": True,
            }
        ]
        self.stub.people["people"].append(person("a-long-login-" * 5 + "@example.com", "editor", "E" * 60))
        self.stub.people["groups"][0]["name"] = "A group with a long name of sixty characters, as many as may"
        self.stub.readers = {"readers": {"people": [], "groups": ["g1"]}, "shared": True, "unread": False}
        self.stub.manuscripts["truncated"] = True
        self.stub.manuscripts["readers"] = {"people": [], "groups": ["g1"]}
        self.stub.manuscripts["manuscripts"][0].update(title=LONG_TITLE, main="paper/" + "long-name-" * 12 + "main.tex")
        self.stub.github["repositories"][0]["name"] = "example/" + "a-long-repository-name-" * 4

    def screens(self, page):
        """Go through the page's screens, naming each once it stands."""
        self.expect(page.locator("[data-paper]")).to_have_count(len(self.stub.papers))
        yield "list"
        page.locator("#account-open").click()
        yield "account"
        page.keyboard.press("Escape")
        page.locator("[data-key='broken/remove']").click()
        yield "remove"
        page.keyboard.press("Escape")
        page.locator("#connect-open").click()
        page.locator("#connect-other summary").click()
        self.expect(page.locator("#connect-copy")).to_be_enabled()
        self.expect(page.locator(".agent-row")).to_have_count(1)
        yield "connect"
        page.keyboard.press("Escape")
        page.locator("#people-open").click()
        self.expect(page.locator("#people-list .agent-row")).to_have_count(5)
        yield "people"
        page.locator("[data-key='group/g1']").click()
        yield "group"
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        page.locator("[data-key='heat-pump/more']").click()
        yield "more"
        page.locator("[data-key='heat-pump/readers']").click()
        self.expect(page.locator("#readers-choice .tick")).to_have_count(6)
        yield "readers"
        page.keyboard.press("Escape")
        page.locator("#add-open").click()
        page.locator("#add-places label").first.click()
        self.expect(page.locator("#add-mains label")).to_have_count(3)
        self.expect(page.locator("#add-choice .tick")).to_have_count(6)
        yield "add"

    def test_nothing_is_wider_than_the_window(self):
        for lang in ("ko", "en"):
            page = self.open(lang=lang)
            for screen in self.screens(page):
                for width in WIDTHS:
                    page.set_viewport_size({"width": width, "height": 800})
                    self.assertEqual(page.evaluate(TOO_WIDE), [], (lang, screen, width))

    def test_a_finger_has_44_pixels(self):
        for width in (344, 768):
            page = self.open(width=width, has_touch=True, is_mobile=True)
            for screen in self.screens(page):
                self.assertEqual(page.evaluate(TOO_SMALL), [], (screen, width))
            sizes = "all => all.map(one => parseFloat(getComputedStyle(one).fontSize))"
            fields = page.locator("input[type=text], input[type=search], select").evaluate_all(sizes)
            self.assertEqual([size for size in fields if size < 16], [], "iOS zooms the page on a smaller field")

    def test_the_numbers_stand_under_each_other(self):
        page = self.open()
        self.expect(self.row(page, "older")).to_be_visible()
        ends = page.locator(".counts").evaluate_all(
            "all => all.map(one => Math.round(one.getBoundingClientRect().right))"
        )
        self.assertEqual(len(set(ends)), 1, ends)

    def test_the_viewers_theme_is_the_pages(self):
        page = self.open()
        ground = "getComputedStyle(document.body).color + getComputedStyle(document.documentElement).backgroundColor"
        light = page.evaluate(ground)
        page.evaluate("localStorage.setItem('pinPrefs', '{\"theme\": \"dark\"}')")
        page.reload()
        self.assertEqual(page.evaluate("document.documentElement.dataset.theme"), "dark")
        self.assertNotEqual(page.evaluate(ground), light)

    def test_reduced_motion_stands_still(self):
        moving = "() => document.getAnimations().filter(one => one.playState === 'running').length"
        for reduced, still in (("no-preference", False), ("reduce", True)):
            page = self.open(reduced_motion=reduced)
            self.expect(self.row(page, "fresh")).to_be_visible()
            self.assertEqual(page.evaluate(moving) == 0, still)

    def test_the_keyboard_reaches_every_control_of_a_line(self):
        self.stub.papers = [self.stub.papers[7]]
        page = self.open()
        self.expect(self.row(page, "forked")).to_be_visible()
        page.locator("#find").focus()
        reached = []
        for _ in range(3):
            page.keyboard.press("Tab")
            reached.append(page.evaluate("document.activeElement.dataset.key"))
        self.assertEqual(reached, ["forked/open", "forked/refetch", "forked/more"])
