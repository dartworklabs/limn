"""Exercise the built guides directly from disk, without a web server."""

import itertools
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright

SITE = Path(__file__).resolve().parents[2] / "build/docs"
WALKTHROUGH = Path(__file__).resolve().parents[1] / "assets/walkthrough"


LANGUAGES = [("en", SITE), ("ko", SITE / "ko")]
PAGES = tuple(sorted(page.stem for page in SITE.glob("*.html")))
# The device groups of docs/handbook/viewer.md: desktop, phone, tablet, foldable.
SIZES = ((1440, 900), (390, 844), (320, 720), (768, 1024), (1024, 768), (344, 882), (673, 841), (841, 673))

# Each screenshot, a page that shows it, and a word its description must contain.
SCREENSHOTS = (
    ("pdf", "first-pin", "Details", "자세히"),
    ("step-1", "first-pin", "sentence", "문장"),
    ("step-2", "first-pin", "Save pin", "핀 저장"),
    ("step-3", "first-pin", "mark", "번호"),
    ("step-4", "first-pin", "Reply", "답글"),
    ("review", "review", "awaiting review", "검토를 기다리는"),
    ("viewer", "viewer", "outline", "목차"),
    ("terminal", "start", "address", "address"),
    ("pdf-pin", "start", "number 1", "번호 1"),
    ("pdf-rebuild", "start", "Rebuild", "재빌드"),
    ("demo", "try", "Changed 26 to 24", "26을 24로 고쳤습니다"),
    ("access", "share", "Manage from the viewer", "화면 관리로 전환"),
)


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    """Share one browser between the tests of this file."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.mark.parametrize("language", ["en", "ko"])
def test_every_screenshot_is_checked(language: str) -> None:
    """A screenshot added to the guide must also be added to SCREENSHOTS, and each needs its dark twin."""
    on_disk = {image.name.removesuffix(f".{language}.png") for image in WALKTHROUGH.glob(f"*.{language}.png")}
    assert on_disk == {f"{name}{theme}" for name, *_ in SCREENSHOTS for theme in ("", ".dark")}


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(("language", "directory"), LANGUAGES)
def test_illustrated_guide_offline(browser: Browser, language: str, directory: Path, theme: str) -> None:
    """Each localized screenshot must load offline in the reader's theme, fit a phone and describe its target."""
    page = browser.new_page(offline=True, viewport={"width": 390, "height": 844}, color_scheme=theme)
    for name, html, english, korean in SCREENSHOTS:
        page.goto((directory / f"{html}.html").as_uri())
        light, dark = (page.locator(f'img[src$="/{name}{twin}.{language}.png"]') for twin in ("", ".dark"))
        image, other = (light, dark) if theme == "light" else (dark, light)
        description = english if language == "en" else korean
        expect(image).to_have_attribute("alt", re.compile(description, re.IGNORECASE))
        image.evaluate("img => img.decode()")
        expect(image).to_be_visible()
        expect(other).to_be_hidden()
        box = image.evaluate(
            "img => { const r = img.getBoundingClientRect();"
            " return {left: r.left, right: r.right, width: r.width, height: r.height,"
            " fit: window.innerWidth} }"
        )
        assert box["left"] >= 0 and box["right"] <= box["fit"], box
        assert box["width"] > 0 and box["height"] > 0, box
    page.close()


@pytest.mark.parametrize(("language", "directory"), LANGUAGES)
def test_every_page_fits_every_device(browser: Browser, language: str, directory: Path) -> None:
    """No page may scroll sideways on any supported device, raise a script error or ask another host for a file."""
    page = browser.new_page()
    problems: list[object] = []
    page.on("pageerror", lambda error: problems.append(error))
    page.on("request", lambda request: None if request.url.startswith("file:") else problems.append(request.url))
    for name in PAGES:
        page.goto((directory / f"{name}.html").as_uri())
        for width, height in SIZES:
            page.set_viewport_size({"width": width, "height": height})
            extra = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            if extra > 0:
                problems.append((language, name, width, extra))
    page.close()
    assert not problems


def test_both_languages_share_one_layout(browser: Browser) -> None:
    """The layout is recognised from the text, so a phrase changed in one language must not drop it there."""
    shapes = {
        "guide": (".paths > li", ".film video", ".film-steps > li"),
        "first-pin": (".steps > li",),
        "review": (".life > li", ".beside > ol > li"),
        "viewer": (".regions > li", ".badge", ".badge-question", ".badge-review", ".badge-warn", ".keys kbd"),
        "install": (".choice > [role=tabpanel]",),
        "start": (".steps > li",),
        "agent": (".beside > ol > li",),
        "help": (".symptoms details",),
    }
    page = browser.new_page()
    for name, selectors in shapes.items():
        counts = {}
        for language, directory in LANGUAGES:
            page.goto((directory / f"{name}.html").as_uri())
            counts[language] = [page.locator(selector).count() for selector in selectors]
        assert counts["en"] == counts["ko"], (name, selectors)
        assert all(counts["en"]), (name, selectors, counts["en"])
    page.close()


def test_film_plays_stops_and_follows_its_captions(browser: Browser) -> None:
    """The film starts by itself, stops on request, jumps to a caption's part and offers to play again."""
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto((SITE / "guide.html").as_uri())
    video = page.locator(".film video")
    captions = page.locator(".film-steps button")
    page.get_by_role("button", name="Pause").click()
    assert video.evaluate("v => v.paused && !v.controls")
    captions.nth(3).click()
    expect(captions.nth(3)).to_have_attribute("aria-current", "step")
    expect(page.locator(".film-steps [aria-current]")).to_have_count(1)
    start = json.loads(video.get_attribute("data-times") or "")["desk"][3]
    assert start <= video.evaluate("v => v.currentTime") < start + 2
    video.evaluate("v => { v.currentTime = v.duration - 0.05 }")
    page.get_by_role("button", name="Watch again").click()
    page.get_by_role("button", name="Pause").wait_for()
    page.close()


def test_film_keeps_its_place_in_another_theme_and_width(browser: Browser) -> None:
    """The dark theme and a phone get their own picture without losing the reader's place in the story."""
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto((SITE / "guide.html").as_uri())
    video = page.locator(".film video")
    captions = page.locator(".film-steps button")
    captions.nth(3).click()
    page.get_by_role("button", name="Pause").click()
    page.evaluate("document.documentElement.classList.replace('light', 'dark')")
    expect(video).to_have_attribute("src", re.compile(r"film-desk\.en\.dark\.mp4$"))
    expect(captions.nth(3)).to_have_attribute("aria-current", "step")
    page.wait_for_function("document.querySelector('.film video').readyState >= 2")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(video).to_have_attribute("src", re.compile(r"film-phone\.en\.dark\.mp4$"))
    page.wait_for_function("document.querySelector('.film video').readyState >= 2")
    expect(captions.nth(3)).to_have_attribute("aria-current", "step")
    assert video.evaluate("v => v.paused")
    page.close()


def test_caption_times_fit_the_films(browser: Browser) -> None:
    """Each film is as long as film.json says, so the last caption's bar fills when the film ends."""
    page = browser.new_page()
    page.goto((SITE / "guide.html").as_uri())
    for language, cuts in json.loads((Path(__file__).parent / "film.json").read_text("utf-8")).items():
        for (cut, times), theme in itertools.product(cuts.items(), ("light", "dark")):
            length = page.evaluate(
                "src => new Promise((done, fail) => { const film = document.createElement('video');"
                " film.onloadedmetadata = () => done(film.duration);"
                " film.onerror = () => fail(new Error(src)); film.src = src })",
                f"_static/film/film-{cut}.{language}.{theme}.mp4",
            )
            assert times == sorted(times) and abs(length - times[-1]) < 0.1, (language, cut, theme, length)
    page.close()


def test_film_stays_still_when_motion_is_reduced(browser: Browser) -> None:
    """With reduced motion nothing moves until the reader asks, and a caption shows the end of its part."""
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto((SITE / "ko/guide.html").as_uri())
    page.get_by_role("button", name="멈춤").wait_for()
    page.emulate_media(reduced_motion="reduce")
    page.get_by_role("button", name="재생").wait_for()
    page.goto((SITE / "ko/guide.html").as_uri())
    video = page.locator(".film video")
    page.get_by_role("button", name="재생").wait_for()
    page.wait_for_timeout(500)
    assert video.evaluate("v => v.paused && v.currentTime === 0")
    pictures = set()
    for caption in page.locator(".film-steps button").all():
        caption.click()
        expect(caption).to_have_attribute("aria-current", "step")
        # A time alone moves the bar over the captions; the picture changes only once that part is loaded.
        page.wait_for_function("(v => v.readyState >= 2 && !v.seeking)(document.querySelector('.film video'))")
        pictures.add(video.screenshot())
        assert video.evaluate("v => v.paused")
    assert len(pictures) == 5
    page.close()


def test_copy_button_takes_the_whole_command(browser: Browser) -> None:
    """The button copies exactly the command, including the part scrolled out of sight."""
    context = browser.new_context(viewport={"width": 390, "height": 844})
    context.grant_permissions(["clipboard-read", "clipboard-write"])
    page = context.new_page()
    page.goto((SITE / "start.html").as_uri())
    page.get_by_role("button", name="Copy").first.click()
    page.get_by_role("button", name="Copied").wait_for()
    command = "limn serve --manuscript . --main main.tex --port 18300 --auth local"
    assert page.evaluate("navigator.clipboard.readText()") == command
    # A browser that refuses leaves the command selected instead of doing nothing.
    page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('refused')) }")
    install = page.locator("div.highlight", has_text="uv tool install .")
    install.get_by_role("button", name="Copy").first.click()
    assert page.evaluate("getSelection().toString().trim()").startswith("uv tool install .")
    context.close()


@pytest.mark.parametrize(
    ("directory", "system", "anchor"),
    [(SITE, "Debian or Ubuntu", "debian-or-ubuntu"), (SITE / "ko", "Debian이나 Ubuntu", "debian이나-ubuntu")],
)
def test_installation_shows_one_system(browser: Browser, directory: Path, system: str, anchor: str) -> None:
    """Each system has a tab that keys and links reach, and without the script both sections stay readable."""
    page = browser.new_page()
    page.goto((directory / "install.html").as_uri())
    mac, debian = page.get_by_role("tab", name="macOS"), page.get_by_role("tab", name=system)
    mac.click()
    expect(page.get_by_role("tabpanel")).to_contain_text("brew install")
    mac.press("ArrowRight")
    expect(debian).to_be_focused()
    expect(page.get_by_role("tabpanel")).to_contain_text("apt install")
    mac.click()
    page.evaluate("anchor => { location.hash = anchor }", anchor)
    expect(debian).to_have_attribute("aria-selected", "true")
    for size in ({"width": 390, "height": 844}, {"width": 1440, "height": 900}):
        page.set_viewport_size(size)
        page.goto("about:blank")
        page.goto((directory / "install.html").as_uri() + f"#{anchor}")
        expect(debian).to_have_attribute("aria-selected", "true")
        # The tab that names the system is in sight, not under the page's fixed head, once the page has scrolled there.
        page.wait_for_function(
            "tab => { const r = tab.getBoundingClientRect();"
            " return tab.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)) }",
            arg=debian.element_handle(),
        )
    page.close()


@pytest.mark.parametrize(("language", "directory"), LANGUAGES)
def test_pages_read_without_scripts(browser: Browser, language: str, directory: Path) -> None:
    """Without scripts both systems stay readable, each picture shows once and the film has its own controls."""
    page = browser.new_page(java_script_enabled=False)
    page.goto((directory / "install.html").as_uri())
    for name in ("macOS", "Debian"):
        expect(page.get_by_role("heading", name=name)).to_be_visible()
    page.goto((directory / "first-pin.html").as_uri())
    expect(page.locator(".steps img:visible")).to_have_count(4)
    page.goto((directory / "guide.html").as_uri())
    expect(page.locator(f'.film video[controls][poster$="film-desk.{language}.light.jpg"]')).to_be_visible()
    page.close()


@pytest.mark.parametrize(("width", "height"), [(1024, 768), (1440, 900)])
def test_pictures_and_buttons_cover_no_text(browser: Browser, width: int, height: int) -> None:
    """The picture that stays in sight never lies over its list, nor a copy button over a command."""
    page = browser.new_page(viewport={"width": width, "height": height})
    page.goto((SITE / "viewer.html").as_uri())
    page.evaluate("document.querySelector('.regions li:nth-child(3)').scrollIntoView({behavior: 'instant'})")
    page.evaluate("scrollBy({top: -200, behavior: 'instant'})")
    assert page.evaluate(
        "() => { const r = document.querySelector('.regions li:nth-child(3) p').getBoundingClientRect();"
        " return !document.elementFromPoint(r.x + 40, r.y + 10).closest('.shot') }"
    )
    for name in PAGES:
        page.goto((SITE / f"{name}.html").as_uri())
        covered = page.evaluate(
            """() => [...document.querySelectorAll('.copy')].filter(button => {
                 const box = button.getBoundingClientRect(), range = document.createRange();
                 const texts = document.createTreeWalker(button.parentElement.querySelector('pre'), NodeFilter.SHOW_TEXT);
                 while (texts.nextNode()) {
                   if (!texts.currentNode.data.trim()) continue;
                   range.selectNodeContents(texts.currentNode);
                   if ([...range.getClientRects()].some(t => t.right > box.left && t.left < box.right
                     && t.bottom > box.top + 2 && t.top < box.bottom - 2)) return true;
                 }
                 return false;
               }).length"""
        )
        assert not covered, name
    page.close()


@pytest.mark.parametrize(("language", "directory"), LANGUAGES)
@pytest.mark.parametrize(("width", "height"), [(1440, 900), (390, 844)])
def test_landing_page_tells_the_revision_as_it_scrolls(
    browser: Browser, language: str, directory: Path, width: int, height: int
) -> None:
    """The comment, the revision and the approval come onto the manuscript one after another, beside their own text."""
    page = browser.new_page(viewport={"width": width, "height": height}, reduced_motion="reduce")
    page.goto((directory / "index.html").as_uri())
    assert page.evaluate("document.documentElement.lang") == language
    notes = {name: page.locator(f".slip.{name}") for name in ("alice", "agent", "bob")}
    shown = [{"alice", "agent", "bob"}, {"alice"}, {"alice", "agent"}, {"alice", "agent", "bob"}]
    for step, names in enumerate(shown):
        if step:
            page.locator(".step h2").nth(step - 1).evaluate(
                "h => scrollBy(0, h.getBoundingClientRect().top - innerHeight * 0.68)"
            )
        expect(page.locator(".story")).to_have_attribute("data-step", str(step))
        for name, note in notes.items():
            expect(note).to_have_css("opacity", "1" if name in names else "0")
        expect(page.locator(".page ins")).to_be_visible(visible=step != 1)
        if step:
            # The manuscript never lies over the text that goes with it.
            assert (
                page.locator(".step h2")
                .nth(step - 1)
                .evaluate(
                    "h => { const r = h.getBoundingClientRect(); return h === document.elementFromPoint(r.x + 8, r.y + 8) }"
                )
            )
    page.close()


def test_landing_page_leads_to_the_guide_and_the_other_language(browser: Browser) -> None:
    """Every link into the site opens, the film stops on request and the button copies both commands."""
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    context.grant_permissions(["clipboard-read", "clipboard-write"])
    page = context.new_page()
    for directory in (SITE, SITE / "ko"):
        page.goto((directory / "index.html").as_uri())
        for link in page.locator('a:not([href^="http"]):not([href^="#"])').all():
            assert (directory / (link.get_attribute("href") or "")).is_file()
    page.get_by_role("link", name="English").click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    page.get_by_role("button", name="Copy").click()
    page.get_by_role("button", name="Copied").wait_for()
    assert re.fullmatch(
        r"uv tool install git\+https://\S+@v[\d.]+\nlimn demo", page.evaluate("navigator.clipboard.readText()")
    )
    page.locator(".screen").scroll_into_view_if_needed()
    page.locator(".screen").evaluate("s => s.scrollIntoView({block: 'center', behavior: 'instant'})")
    page.get_by_role("button", name="Pause").click()
    page.get_by_role("button", name="Play").wait_for()
    page.get_by_role("link", name="User guide").first.click()
    expect(page.locator(".paths > li")).to_have_count(3)
    context.close()


def test_landing_page_reads_without_scripts(browser: Browser) -> None:
    """Without scripts every note lies on the manuscript, the film has its own controls and no dead button shows."""
    page = browser.new_page(java_script_enabled=False)
    page.goto((SITE / "index.html").as_uri())
    for name in ("alice", "agent", "bob"):
        expect(page.locator(f".slip.{name}")).to_have_css("opacity", "1")
    expect(page.locator(".screen video[controls]")).to_be_visible()
    expect(page.locator("button:visible")).to_have_count(0)
    page.close()


# On a busy machine, a page Chromium opens from disk can read an older search than the one just stored, or none. This leaves
# one, for a word the guide does not have, in the storage of every page a result opens.
OLDER_SEARCH = (
    "if (!location.pathname.endsWith('/search.html')) localStorage.setItem('sphinx_highlight_terms', 'zebra')"
)


def search(page: Page, words: str) -> None:
    """Search for words from the guide's own box and wait for the end of the search. With the heading that says so comes a
    sentence above the results that moves them down, so a button pressed on a link before it is let go beside the link:
    no click."""
    page.locator('input[name="q"]').fill(words)
    page.locator('input[name="q"]').press("Enter")
    page.get_by_role("heading", name=re.compile("^(Search Results|검색 결과)$")).wait_for()


@pytest.mark.parametrize(
    ("directory", "several", "one", "none"),
    [
        (SITE, r"found \d+ pages matching", "found one page matching", "did not match any documents"),
        (
            SITE / "ko",
            r"^검색을 마쳤습니다\. \d+쪽을 찾았습니다\.$",
            "^검색을 마쳤습니다\\. 1쪽을 찾았습니다\\.$",
            "문서가 없",
        ),
    ],
    ids=["en", "ko"],
)
def test_the_end_of_a_search_is_said(browser: Browser, directory: Path, several: str, one: str, none: str) -> None:
    """How many pages were found stands over the results in the reader's language: Sphinx has no Korean words for it."""
    page = browser.new_page()
    summary = page.locator("#search-results .search-summary, #search-results > p").first
    found: list[str] = []
    for words, said in (("PDF", several), ("zzzzqqqq", none)):
        page.goto((directory / "search.html").as_uri() + f"?q={words}")
        expect(summary).to_have_text(re.compile(said))
        found.append(summary.inner_text())
    page.evaluate("_finishSearch(1)")
    expect(summary).to_have_text(re.compile(one))
    page.close()


def test_search_opens_what_it_found(browser: Browser) -> None:
    """A result must not land on a closed line or tab that hides the words the reader searched for."""
    page = browser.new_page()
    page.add_init_script(OLDER_SEARCH)
    page.goto((SITE / "guide.html").as_uri())
    search(page, "synctex")
    page.locator("#search-results a", has_text="Troubleshooting").click()
    opened = page.locator(".symptoms details[open]")
    expect(opened).to_have_count(1)
    expect(opened).to_contain_text(".synctex.gz")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # Ubuntu is also the name of a tab.
    for words, system in (("homebrew", "macOS"), ("texlive", "Debian or Ubuntu"), ("ubuntu", "Debian or Ubuntu")):
        search(page, words)
        page.locator("#search-results a", has_text="Install").first.click()
        expect(page.get_by_role("tab", name=system)).to_have_attribute("aria-selected", "true")
    assert not errors
    page.close()


def test_every_result_opens_what_it_found_in_a_new_tab(browser: Browser) -> None:
    """Each link must hold the words before it is used: one tab uses up the stored ones, a middle click is no click event."""
    context = browser.new_context()
    context.add_init_script(OLDER_SEARCH)
    page = context.new_page()
    page.goto((SITE / "guide.html").as_uri())
    search(page, "latex")
    for title in ("Install", "Troubleshooting"):
        with context.expect_page() as opened:
            page.locator("#search-results a", has_text=title).first.click(button="middle")
        expect(opened.value.locator(".highlighted").first).to_be_visible()
    context.close()


@pytest.mark.parametrize(
    ("query", "title", "target", "heading"),
    [
        ("PDF 오류", "문제 해결", "help.html", "Troubleshooting"),
        # 휴지통 alone is on three pages: the two-letter 역할 must narrow it to one.
        ("역할 휴지통", "공저자와 원고 공유하기", "share.html", "Share a manuscript"),
        ("핀 담당", "검토하고 대화하기", "review.html", "Review and discuss"),
        ("쪽 단축키", "화면 한눈에 보기", "viewer.html", "The viewer at a glance"),
        # 쪽 alone is on four pages and 오류 on two: the one-letter 쪽 must be found through its padded index entry.
        ("쪽 오류", "문제 해결", "help.html", "Troubleshooting"),
        # 알림 alone is on two pages, and this page has 태그 only with endings attached (태그한, 태그하면):
        # prefix indexing must find it.
        ("태그 알림", "검토하고 대화하기", "review.html", "Review and discuss"),
    ],
)
def test_korean_search_and_translation(browser: Browser, query: str, title: str, target: str, heading: str) -> None:
    """Keep short terms mandatory, match attached particles, and switch languages on the same topic."""
    page = browser.new_page()
    page.goto((SITE / "ko/guide.html").as_uri())
    search(page, query)
    hits = page.locator("#search-results li a")
    assert hits.all_text_contents() == [title]
    hits.click()
    page.locator('a[hreflang="en"]').click()
    expect(page).to_have_url((SITE / target).as_uri())
    expect(page.locator("html")).to_have_attribute("lang", "en")
    # The heading's own text, without the permalink Sphinx appends.
    title_text = page.locator("h1").evaluate(
        "h => [...h.childNodes].filter(n => !(n.classList && n.classList.contains('headerlink')))"
        ".map(n => n.textContent).join('').trim()"
    )
    assert title_text == heading
    page.close()
