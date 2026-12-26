"""What docs/handbook/api.md says of a route, held against what the route answers.

An agent of another repository reads that page and not the code, so a field, a path or a status the server has and the
page lacks is one the agent cannot know of.

Run: uv run pytest -q src/limn/web/tests/test_api_page.py
"""

import ast
import re
import typing
from pathlib import Path
from unittest import mock

from limn.administration import update_request_service
from limn.pins.location import http as location_http
from limn.runtime.documents import Doc, DocKind

from helpers import UI_EN
from helpers_access import ALICE, BOB, AccessBase

HANDBOOK = Path(__file__).resolve().parents[4] / "docs/handbook"
API = (HANDBOOK / "api.md").read_text(encoding="utf-8")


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

    def test_the_update_status_row_says_who_is_refused(self):
        """Neither another person nor an owner without the grant is answered `idle`: both get the 403 the row names."""
        self.set_people(
            [
                {"login": "alice@example.com", "role": "owner", "name": "Alice"},
                {"login": "bob@example.com", "role": "editor", "name": "Bob"},
            ]
        )
        with mock.patch.object(update_request_service, "grant_for", return_value=None):
            for who in (ALICE, BOB):
                code, data = self.call("GET", "/api/update/status", headers=who)
                self.assertEqual((code, data["reason"]), (403, "owner_only"))
        text = row("| `GET /api/update/status` |")
        self.assertIn("`403 owner_only`", text)
        self.assertNotIn("다른 사람의 요청이거나 기록이 없으면 `idle`", text)

    def test_every_role_list_names_what_a_viewer_may_send(self):
        """A viewer may ask for the latest release, so each page that lists a viewer's requests says so."""
        self.set_people([{"login": "bob@example.com", "role": "viewer", "name": "Bob"}])
        with mock.patch.object(update_request_service, "latest_version", return_value="9.0.0"):
            self.assertEqual(self.call("POST", "/api/update/check", {}, BOB)[0], 200)
        for page, start in (
            ("api.md", "| `viewer` |"),
            ("instances.md", "| `viewer` |"),
            ("operations.md", "- `viewer`:"),
        ):
            lines = [ln for ln in (HANDBOOK / page).read_text(encoding="utf-8").splitlines() if ln.startswith(start)]
            with self.subTest(page=page):
                self.assertEqual(len(lines), 1)
                for path in ("/api/pick", "/api/revision-build", "/api/update/check"):
                    self.assertIn("`%s`" % path, lines[0])

    def test_every_page_names_each_document_kind_that_takes_a_suggested_edit(self):
        """A suggested edit is taken on every kind of Doc.takes_suggestions, and the texts that list them agree - the
        English sentence a refusal shows in the viewer included."""
        words = {
            "tex": "LaTeX",
            "typst": "Typst",
            "hwp": "HWP",
            "word": "Word",
            "markdown": "Markdown",
            "text": "텍스트",
        }
        taken = {k for k in typing.get_args(DocKind) if Doc.takes_suggestions.fget(mock.Mock(kind=k))}
        self.assertEqual(taken, set(words))
        domain = (HANDBOOK / "domain.md").read_text(encoding="utf-8").splitlines()
        texts = {
            "pin row": row("| `POST` | `/api/pin` |"),
            "record row": row("| `suggest` |"),
            "domain term": next(ln for ln in domain if ln.startswith("| **제안 수정(`suggest`)** |")),
            "domain rule": next(ln for ln in domain if ln.startswith("제안을 받는 문서(`takes_suggestions`)")),
        }
        for name, text in texts.items():
            for word in words.values():
                with self.subTest(text=name, word=word):
                    self.assertIn(word, text)
        for word in (*list(words.values())[:-1], "text document"):
            with self.subTest(text="ui_en.json", word=word):
                self.assertIn(word, UI_EN["reason:suggest_unsupported"])


class OtherPages(AccessBase):
    """Sentences of the Handbook that a new document kind left behind."""

    def test_the_line_sync_rule_names_every_kind_whose_pins_have_lines(self):
        """A pin of any Doc.takes_line_pins document follows its text, so the rule may not name some of them only."""
        words = {
            "tex": "LaTeX",
            "typst": "Typst",
            "hwp": "HWP",
            "word": "Word",
            "markdown": "Markdown",
            "text": "텍스트",
            "figure": "그림",
        }
        taken = {k for k in typing.get_args(DocKind) if Doc.takes_line_pins.fget(mock.Mock(kind=k))}
        self.assertEqual(taken, set(words))
        lines = (HANDBOOK / "domain.md").read_text(encoding="utf-8").splitlines()
        rule = next(line for line in lines if "줄 핀에 같은 규칙을 쓴다" in line)
        for word in words.values():
            with self.subTest(word=word):
                self.assertIn(word, rule)
        scope = next(line for line in lines if line.startswith("줄 맞춤은 열린 줄 핀"))
        self.assertNotIn("(LaTeX 핀과 그림 핀)", scope)

    def test_the_main_key_and_detection_of_an_instance_name_typst(self):
        """MAIN takes a .typ file, and limn add without --main finds one, as limn serve does."""
        lines = (HANDBOOK / "instances.md").read_text(encoding="utf-8").splitlines()
        self.assertIn(".typ", next(line for line in lines if line.startswith("| `MAIN` |")))
        self.assertIn(".typ", next(line for line in lines if line.startswith("`--main`과 `--doc`을 생략하면 문서를")))

    def test_the_touch_table_says_where_the_note_goes_with_the_sheet_closed(self):
        """The phone sheet starts closed, and then a pick opens the note beside it and raises no sheet."""
        lines = (HANDBOOK / "viewer.md").read_text(encoding="utf-8").splitlines()
        saving = next(line for line in lines if line.startswith("| 저장 |") and "80%" in line)
        self.assertIn("시트가 접혀 있으면", saving)
        self.assertIn("메모 팝오버", saving)
