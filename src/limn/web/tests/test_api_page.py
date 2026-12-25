"""What docs/handbook/api.md says of a route, held against what the route answers.

An agent of another repository reads that page and not the code, so a field, a path or a status the server has and the
page lacks is one the agent cannot know of.

Run: uv run pytest -q src/limn/web/tests/test_api_page.py
"""

import ast
import re
from pathlib import Path

from limn.pins.location import http as location_http

from helpers_access import AccessBase

API = (Path(__file__).resolve().parents[4] / "docs/handbook/api.md").read_text(encoding="utf-8")


def row(start: str) -> str:
    """The one line of the page that begins with start."""
    lines = [line for line in API.splitlines() if line.startswith(start)]
    assert len(lines) == 1, (start, len(lines))
    return lines[0]


class TheApiPage(AccessBase):
    """The rows an agent looks a request up in."""

    def test_the_meta_row_names_every_field_of_the_answer(self):
        """GET /api/meta answers no field its row is silent about."""
        code, data = self.call("GET", "/api/meta")
        self.assertEqual(code, 200)
        named = set(re.findall(r"`([a-z_]+)", row("| `GET` | `/api/meta` |")))
        self.assertEqual(sorted(set(data) - named), [])

    def test_the_pick_row_names_every_field_of_a_latex_answer(self):
        """POST /api/pick on a LaTeX document: the row's response list is the body's keys (limn.pins.location.http)."""
        tree = ast.parse(Path(location_http.__file__).read_text(encoding="utf-8"))
        body = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_picked_body")
        answer = next(n.value for n in ast.walk(body) if isinstance(n, ast.Return))
        keys = {ast.literal_eval(k) for k in answer.keys}
        listed = re.search(r"응답은 `\{([^}]*)\}`", row("| `POST` | `/api/pick` |"))
        self.assertEqual(set(listed.group(1).split(", ")), keys)

    def test_the_doc_table_lists_every_path_that_answers_for_one_document(self):
        """The source, its pictures and a comparison's picture are read of the document `doc=` names, like the rest."""
        table = row("| `GET` 쿼리 |")
        for path in ("/api/source", "/api/asset", "/api/revision-asset"):
            with self.subTest(path=path):
                self.assertIn("`%s`" % path, table)

    def test_the_comparison_limit_names_an_option_the_server_has(self):
        """The time limit of a comparison follows an option of `limn serve`, by the name the command takes."""
        options = re.findall(r"`(--[a-z-]+)`", row("| `latexmk` |"))
        self.assertEqual(options, ["--build-timeout"])
