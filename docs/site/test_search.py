"""Exercise the built guides directly from disk, without a web server."""

from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright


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
    site = Path(__file__).resolve().parents[2] / "build/docs"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto((site / "ko/index.html").as_uri())
            search = page.locator('input[name="q"]')
            search.fill(query)
            search.press("Enter")
            page.get_by_role("heading", name="검색 결과").wait_for()
            hits = page.locator("#search-results li a")
            assert hits.all_text_contents() == [title]
            hits.click()
            page.locator('a[hreflang="en"]').click()
            expect(page).to_have_url((site / target).as_uri())
        finally:
            browser.close()
