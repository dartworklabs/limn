"""Configure the shared English and Korean HTML builds. Language is set by the builder."""

from sphinx.application import Sphinx
from sphinx.search import SearchLanguage

project = html_title = "Limn"
extensions = ["myst_parser"]
myst_heading_anchors = 4
html_theme = "shibuya"
html_theme_options = {
    "accent_color": "violet",
    "light_logo": "_static/wordmark-light.svg",
    "dark_logo": "_static/wordmark-dark.svg",
    "show_ai_links": False,
}
templates_path = ["templates"]
html_static_path = ["../assets/brand", "static"]
html_css_files = ["reading.css"]
html_sidebars = {"**": ["sidebars/localtoc.html"]}
html_show_sourcelink = False
html_copy_source = False
html_use_index = False
# Sphinx otherwise fetches a snippet from each result, which fails on file://.
html_show_search_summary = False


class KoreanSearch(SearchLanguage):
    """Index short Korean prefixes too, since Sphinx only partially matches longer queries."""

    lang: str = "ko"
    language_name: str = "Korean"

    # Sphinx treats terms shorter than three characters as optional in mixed queries.
    # Pad only the internal keys, using a separator that cannot occur in a word.
    js_stemmer_code = """
    class Stemmer {
      stemWord(word) { return word.padStart(3, ":"); }
    }
    """

    def stem(self, word: str) -> str:
        """Match the browser's keys while leaving Sphinx's numeric filter intact."""
        return word if word.isdigit() else word.rjust(3, ":")

    def split(self, input: str) -> list[str]:
        """Include both 공유 and 공유하기 so a short query can find words with suffixes."""
        words = super().split(input)
        prefixes = [word[:2] for word in words if len(word) > 2 and "가" <= word[0] <= "힣"]
        return words + prefixes


def setup(app: Sphinx) -> None:
    """Register Korean before Sphinx selects its fallback English indexer."""
    app.add_search_language(KoreanSearch)
