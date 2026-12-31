"""Configure the shared English and Korean HTML builds. Language is set by the builder."""

import sys
from pathlib import Path

from sphinx.application import Sphinx
from sphinx.search import SearchLanguage

sys.path.insert(0, str(Path(__file__).parent))
project = html_title = "Limn"
extensions = ["myst_parser", "guide_layout"]
myst_enable_extensions = ["html_image"]
myst_heading_anchors = 4
# index.html is the landing page, which tools/build_docs.py writes.
root_doc = "guide"
html_theme = "shibuya"
html_theme_options = {
    "accent_color": "gray",
    "light_logo": "_static/wordmark-light.svg",
    "dark_logo": "_static/wordmark-dark.svg",
    "logo_target": "index.html",
    "show_ai_links": False,
    # The page list also shows the headings of the page being read.
    "toctree_collapse": True,
    "toctree_titles_only": False,
    "toctree_maxdepth": 2,
}
templates_path = ["templates"]
html_static_path = ["../assets/brand", "static"]
html_css_files = ["reading.css", "guide.css"]
html_js_files = ["guide.js"]
html_sidebars = {"**": ["sidebars/localtoc.html"]}
html_show_sourcelink = False
html_copy_source = False
html_use_index = False
# Sphinx otherwise fetches a snippet from each result, which fails on file://.
html_show_search_summary = False


class KoreanSearch(SearchLanguage):
    """Match Korean terms even when particles or verb endings are attached."""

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
        """Index the prefixes of Korean words so 핀 finds 핀마다 and 공유 finds 공유하기."""
        words = super().split(input)
        prefixes = [word[:end] for word in words if "가" <= word[0] <= "힣" for end in range(1, len(word))]
        return words + prefixes


def setup(app: Sphinx) -> None:
    """Register Korean before Sphinx selects its fallback English indexer."""
    app.add_search_language(KoreanSearch)
