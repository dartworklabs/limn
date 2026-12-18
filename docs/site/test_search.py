"""Exercise the built guides directly from disk, without a web server."""

import re
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

SITE = Path(__file__).resolve().parents[2] / "build/docs"


@pytest.mark.parametrize(
    ("language", "directory", "descriptions"),
    [
        ("en", SITE, ("pin", "Details", "sentence", "Save pin", "mark", "Reply")),
        ("ko", SITE / "ko", ("핀", "자세히", "문장", "핀 저장", "번호", "답글")),
    ],
)
def test_illustrated_guide_offline(language: str, directory: Path, descriptions: tuple[str, ...]) -> None:
    """Each localized screenshot must load offline, fit a phone and describe its target."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(offline=True, viewport={"width": 390, "height": 844})
            page.goto((directory / "index.html").as_uri())
            names = ("overview", "pdf", "step-1", "step-2", "step-3", "step-4")
            for name, description in zip(names, descriptions, strict=True):
                image = page.locator(f'img[src$="{name}.{language}.png"]')
                expect(image).to_have_attribute("alt", re.compile(description, re.IGNORECASE))
                image.evaluate("img => img.decode()")
                expect(image).to_be_visible()
                assert image.evaluate("img => img.getBoundingClientRect().right <= window.innerWidth")
        finally:
            browser.close()


@pytest.mark.parametrize(
    ("query", "title", "target"),
    [
        ("PDF 오류", "문제 해결", "help.html"),
        ("핀 휴지통", "공저자와 원고 공유하기", "share.html"),
        ("핀 담당자", "공저자와 원고 공유하기", "share.html"),
    ],
)
def test_korean_search_and_translation(query: str, title: str, target: str) -> None:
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
        finally:
            browser.close()
