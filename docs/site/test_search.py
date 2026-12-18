"""Exercise the built guides directly from disk, without a web server."""

from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def test_korean_search_requires_short_words_and_links_to_the_matching_translation() -> None:
    """A PDF page without errors must not match 'PDF 오류', even though 오류 has only two syllables."""
    site = Path(__file__).resolve().parents[2] / "build/docs"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto((site / "ko/index.html").as_uri())
            search = page.locator('input[name="q"]')
            search.fill("PDF 오류")
            search.press("Enter")
            page.get_by_role("heading", name="검색 결과").wait_for()
            hits = page.locator("#search-results li a")
            assert hits.all_text_contents() == ["문제 해결"]
            hits.click()
            page.locator('a[hreflang="en"]').click()
            expect(page).to_have_url((site / "help.html").as_uri())
        finally:
            browser.close()
