"""The words of a main sync that did not happen (documents/view-meta.ts SYNC_REASON): the status line, the sync badge
and [이유] say why in the reader's language. The server names the reason with a code word (limn.sync.rules), and a code
word that the table lacks would stand on the screen as it is, so the table is held against every reason that the server
gives.

What is said names the PDF only where there is one: a Markdown or text document is drawn from its source.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_sync_reasons.py
"""

import json
import typing
import unittest

from limn.sync import rules
from limn.viewer.tests.test_viewer_search import PAGES, SearchBase, put_build, search_pdf

from helpers import extract_js_fn, js_const, js_i18n, ps, run_node
from helpers_figure import startup_documents
from helpers_notices import node_or_skip

# Every reason that a sync status can carry: why a pull stopped or failed, and the reasons of the statuses that no pull
# answers.
REASONS = [
    *typing.get_args(rules.SkipReason),
    *typing.get_args(rules.FailReason),
    rules.deferred("")["reason"],
    rules.unexpected("")["reason"],
    "build_failed",
]


class SyncReasonWords(unittest.TestCase):
    """Why main sync is blocked is said in words, in Korean and in English."""

    def said(self, lang: str) -> dict[str, str]:
        """What [이유] of a blocked sync says (syncWhyText) for each reason of REASONS, in lang."""
        node_or_skip(self)
        js = [js_i18n(lang), js_const("SYNC_REASON"), "function isMarkdownDoc(){return false;}"]
        js += [extract_js_fn(name) for name in ("tableEntry", "oldPdfNote", "syncWhyText")]
        js.append(
            "console.log(JSON.stringify(Object.fromEntries(%s.map(reason=>"
            "[reason,syncWhyText({state:'blocked',reason})]))));" % json.dumps(REASONS)
        )
        return json.loads(run_node("\n".join(js)))

    def test_every_reason_of_the_server_is_said_in_words(self):
        """No reason reaches the reader as the server's code word, and no two reasons read the same."""
        for lang in ("ko", "en"):
            said = self.said(lang)
            for reason, text in said.items():
                with self.subTest(lang=lang, reason=reason):
                    self.assertNotIn(" — %s · " % reason, text)
                    if lang == "en":
                        self.assertFalse(any("가" <= c <= "힣" for c in text), text)
            self.assertEqual(len(set(said.values())), len(REASONS), said)

    def test_a_reason_claims_no_more_than_the_server_found(self):
        """One reason stands for several causes: git may be unable to read a folder that is a repository, the branch
        without a remote one may be another than main, main may follow another branch, and the lock may be a ref's."""
        too_much = {
            "ko": {
                "not_git": "저장소가 아닙니다",
                "no_upstream": "main 업",
                "not_main": "main이 아닙",
                "locked": "index",
            },
            "en": {"not_git": "Not a Git", "no_upstream": "for main", "not_main": "isn't main", "locked": "index"},
        }
        for lang, claims in too_much.items():
            said = self.said(lang)
            for reason, claim in claims.items():
                with self.subTest(lang=lang, reason=reason):
                    self.assertNotIn(claim, said[reason])


class SyncInADocumentWithoutAPdf(SearchBase):
    """Main sync is blocked while the document on screen is one that the browser draws from its source."""

    def setUp(self):
        """Serve a built manuscript (ms) and a Markdown document (nt)."""
        super().setUp()
        src = self.main.parent
        (src / "note.md").write_text("# Review note\n\nFollow-up discussion.\n", encoding="utf-8")
        docs = startup_documents.make_docs(["ms=Manuscript:main.tex", "nt=Note:note.md"], src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        put_build(docs[0], self.pages_dir.name, search_pdf(), len(PAGES))

    def test_no_pdf_is_named_in_a_markdown_document(self):
        """The badge's description and [이유] give the reason alone in a Markdown document, and in a PDF document say as
        well that the PDF built before may be on screen."""
        page = self.view()
        for doc, named in (("ms", True), ("nt", False)):
            with self.subTest(doc=doc):
                page.evaluate("doc => switchDocByTab(doc)", doc)
                page.wait_for_function(
                    "doc => DOC === doc && META.kind === (doc === 'nt' ? 'markdown' : 'tex')", arg=doc
                )
                tip, why = page.evaluate("""() => {
                  const sync = {state: 'blocked', reason: 'dirty'};
                  updateSyncBadge(sync);
                  return [document.querySelector('#meta-sync').dataset.tip, syncWhyText(sync)];
                }""")
                for text in (tip, why):
                    self.assertIn("로컬에 커밋되지 않은 수정이 있습니다", text)
                    self.assertEqual("기존 PDF가 보일 수 있습니다" in text, named, text)


if __name__ == "__main__":
    unittest.main()
