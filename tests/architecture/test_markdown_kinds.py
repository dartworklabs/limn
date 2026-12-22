"""Every Markdown pin kind the viewer stores is taught where agents and readers look for it.

The viewer saves a Markdown block pin as kind `md:<block>`, the block kinds being markdown/view-levels.ts's BLOCK_KINDS
(docs/adr/0025-html-document-surface.md D3; `front` and `math` from docs/adr/0032-markdown-front-matter.md D4, D9), and a
section pin as `md:section`. The server takes any string, so nothing else stops a new block kind from reaching agents
unexplained: this test keeps the agent contract (docs/handbook/api.md: the Markdown pins' value list and the record
schema's kind row), the viewer topic and the agent skill naming every one of them.

Run: uv run pytest -q tests/architecture/test_markdown_kinds.py
"""

import re
import unittest
from pathlib import Path

import helpers_js

ROOT = Path(__file__).resolve().parents[2]
SURFACE = ROOT / "src" / "limn" / "viewer" / "js" / "markdown" / "view-levels.ts"
API = ROOT / "docs" / "handbook" / "api.md"
TAUGHT = (
    ROOT / "docs" / "handbook" / "viewer.md",
    ROOT / "skills" / "limn" / "references" / "markdown-text-pins.md",
)


def stored_kinds() -> list[str]:
    """md:<block> for every block kind of BLOCK_KINDS in markdown/view-levels.ts, then md:section."""
    src = helpers_js.module_text(SURFACE)
    init = helpers_js.statement_init(helpers_js.module_declaration(src, "BLOCK_KINDS"), "BLOCK_KINDS")
    assert init.startswith("["), "markdown/view-levels.ts has no BLOCK_KINDS list"
    return ["md:" + k for k in re.findall(r"'([a-z]+)'", init)] + ["md:section"]


class MarkdownKinds(unittest.TestCase):
    """The kinds the viewer stores against the documents that list them."""

    def test_the_viewer_stores_the_kinds_adr_0032_adds(self):
        """The block kinds include front matter and display math besides ADR-0025's six."""
        self.assertEqual(
            stored_kinds(),
            [
                "md:paragraph",
                "md:item",
                "md:table",
                "md:code",
                "md:quote",
                "md:html",
                "md:front",
                "md:math",
                "md:section",
            ],
        )

    def test_api_md_lists_every_kind_in_the_value_list_and_the_record_schema(self):
        """api.md §Markdown 문서의 핀's value list and the record schema's kind row each name every stored kind."""
        api = API.read_text(encoding="utf-8")
        values = api[api.index("## Markdown 문서의 핀") : api.index("## 텍스트 문서의 핀")]
        row = next(line for line in api.splitlines() if line.startswith("| `kind` | ") and "md:paragraph" in line)
        for kind in stored_kinds():
            with self.subTest(kind=kind):
                self.assertIn("`%s`" % kind, values)
                self.assertIn(kind, row)

    def test_the_viewer_topic_and_the_skill_name_every_kind(self):
        """viewer.md and the skill's reference for Markdown pins each name every stored kind."""
        for path in TAUGHT:
            text = path.read_text(encoding="utf-8")
            for kind in stored_kinds():
                with self.subTest(path=path.name, kind=kind):
                    self.assertIn("`%s`" % kind, text)
