"""Exercise the built guides directly from disk, without a web server."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect, sync_playwright

SITE = Path(__file__).resolve().parents[2] / "build/docs"
WALKTHROUGH = Path(__file__).resolve().parents[1] / "assets/walkthrough"


LANGUAGES = [("en", SITE), ("ko", SITE / "ko")]
PAGES = tuple(sorted(page.stem for page in SITE.glob("*.html") if page.stem != "search"))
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
        "index": (".paths > li", ".film video", ".film-steps > li"),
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
    page.goto((SITE / "index.html").as_uri())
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
    # The dark theme and a phone get their own picture without losing the reader's place in the story.
    page.emulate_media(color_scheme="dark")
    page.evaluate("document.documentElement.classList.replace('light', 'dark')")
    expect(video).to_have_attribute("src", re.compile(r"film-desk\.en\.dark\.mp4$"))
    page.set_viewport_size({"width": 390, "height": 844})
    expect(video).to_have_attribute("src", re.compile(r"film-phone\.en\.dark\.mp4$"))
    page.close()


def test_film_stays_still_when_motion_is_reduced(browser: Browser) -> None:
    """With reduced motion nothing moves until the reader asks, and a caption shows the end of its part."""
    page = browser.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page.goto((SITE / "ko/index.html").as_uri())
    video = page.locator(".film video")
    page.get_by_role("button", name="재생").wait_for()
    page.wait_for_timeout(500)
    assert video.evaluate("v => v.paused && v.currentTime === 0")
    page.locator(".film-steps button").nth(1).click()
    expect(page.locator(".film-steps button").nth(1)).to_have_attribute("aria-current", "step")
    assert video.evaluate("v => v.paused && v.currentTime > 0")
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
    page.close()

    plain = browser.new_page(java_script_enabled=False)
    plain.goto((directory / "install.html").as_uri())
    for name in ("macOS", system):
        expect(plain.get_by_role("heading", name=name)).to_be_visible()
    plain.close()


def test_search_opens_the_symptom_it_found(browser: Browser) -> None:
    """A result must not land on a closed line that hides the words the reader searched for."""
    page = browser.new_page()
    page.goto((SITE / "index.html").as_uri())
    page.locator('input[name="q"]').fill("synctex")
    page.locator('input[name="q"]').press("Enter")
    page.locator("#search-results a", has_text="Troubleshooting").click()
    opened = page.locator(".symptoms details[open]")
    expect(opened).to_have_count(1)
    expect(opened).to_contain_text(".synctex.gz")
    page.close()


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
    page.goto((SITE / "ko/index.html").as_uri())
    search = page.locator('input[name="q"]')
    search.fill(query)
    search.press("Enter")
    page.get_by_role("heading", name="검색 결과").wait_for()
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
