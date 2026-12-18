"""Exercise the built guides directly from disk, without a web server."""

import re
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

SITE = Path(__file__).resolve().parents[2] / "build/docs"
WALKTHROUGH = Path(__file__).resolve().parents[1] / "assets/walkthrough"


# Each screenshot, the page that shows it, and a word its description must contain.
SCREENSHOTS = (
    ("overview", "index", "pin", "핀"),
    ("pdf", "first-pin", "Details", "자세히"),
    ("step-1", "first-pin", "sentence", "문장"),
    ("step-2", "first-pin", "Save pin", "핀 저장"),
    ("step-3", "first-pin", "mark", "번호"),
    ("step-4", "first-pin", "Reply", "답글"),
    ("viewer", "viewer", "outline", "목차"),
)


@pytest.mark.parametrize("language", ["en", "ko"])
def test_every_screenshot_is_checked(language: str) -> None:
    """A screenshot added to the guide must also be added to SCREENSHOTS, and a listed one must exist."""
    on_disk = {image.name.removesuffix(f".{language}.png") for image in WALKTHROUGH.glob(f"*.{language}.png")}
    assert on_disk == {name for name, *_ in SCREENSHOTS}


@pytest.mark.parametrize(("language", "directory"), [("en", SITE), ("ko", SITE / "ko")])
def test_illustrated_guide_offline(language: str, directory: Path) -> None:
    """Each localized screenshot must load offline, fit a phone and describe its target."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(offline=True, viewport={"width": 390, "height": 844})
            for name, html, english, korean in SCREENSHOTS:
                page.goto((directory / f"{html}.html").as_uri())
                image = page.locator(f'img[src$="{name}.{language}.png"]')
                description = english if language == "en" else korean
                expect(image).to_have_attribute("alt", re.compile(description, re.IGNORECASE))
                image.evaluate("img => img.decode()")
                expect(image).to_be_visible()
                box = image.evaluate(
                    "img => { const r = img.getBoundingClientRect();"
                    " return {left: r.left, right: r.right, width: r.width, height: r.height,"
                    " fit: window.innerWidth} }"
                )
                assert box["left"] >= 0 and box["right"] <= box["fit"], box
                assert box["width"] > 0 and box["height"] > 0, box
        finally:
            browser.close()


@pytest.mark.parametrize(
    ("query", "title", "target", "heading"),
    [
        ("PDF 오류", "문제 해결", "help.html", "Troubleshooting"),
        # 휴지통 alone is on three pages: the two-letter 역할 must narrow it to one.
        ("역할 휴지통", "공저자와 원고 공유하기", "share.html", "Share a manuscript"),
        ("핀 담당", "검토하고 대화하기", "review.html", "Review and discuss"),
        ("쪽 단축키", "화면 한눈에 보기", "viewer.html", "The viewer at a glance"),
        # The one-letter 쪽 must be found through its padded index entry.
        ("쪽 오류", "문제 해결", "help.html", "Troubleshooting"),
        # On this page 태그 and 담당 appear only with endings attached (태그한, 담당으로): prefix indexing finds them.
        ("태그 담당", "검토하고 대화하기", "review.html", "Review and discuss"),
    ],
)
def test_korean_search_and_translation(query: str, title: str, target: str, heading: str) -> None:
    """Keep short terms mandatory, match attached particles, and switch languages on the same topic."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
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
            expect(page.locator("h1")).to_have_text(re.compile(rf"^{re.escape(heading)}"))
        finally:
            browser.close()
