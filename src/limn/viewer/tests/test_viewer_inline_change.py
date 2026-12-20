"""Changes beside a review pin use the close's own commit and complete, attributable passages only."""

import json
import subprocess
import unittest

from helpers import add_pin, extract_js_fn, jreq, js_const, js_esc, js_hidden_chars, js_markup, ps, run_node
from helpers_access import ALICE, actor
from helpers_browser import BrowserBase


class InlineChange(unittest.TestCase):
    """Run the served request and rendering functions against small history and patch fixtures."""

    def evaluate(self, code: str, *functions: str, extra: str = ""):
        program = "\n".join(extract_js_fn(name) for name in functions)
        out = run_node(f"{extra}\n{program}\n(async () => {{\n{code}\n}})();")
        if out is None:
            self.skipTest("node not available")
        return json.loads(out)

    def test_only_unique_close_references_from_the_named_document(self):
        result = self.evaluate(
            r"""
            const doc = "notes", latest = "a".repeat(40), old = "b".repeat(40);
            rows = [{id: latest, subject: "First (#15)"}, {id: old, subject: "Second (#26)"}];
            const matches = [];
            async function check(...refs) {
              for (const ref of refs) matches.push(await inlineCommit(ref, doc));
            }
            await check(old, "", "unknown", "#15 #26", latest + " " + old, "aaaaaaa bbbbbbb");
            const immediate = requests.length;
            await check("PR #26 (bbbbbbb)", "#15", "#26 (ccccccc)");
            rows.push({id: "b".repeat(39) + "c", subject: "Another (#26)"});
            await check("bbbbbbb", "#26");
            console.log(JSON.stringify({matches, immediate, requests}));
            """,
            "inlineCommit",
            "matchRevision",
            "withDocQuery",
            extra=js_const("REVISION_RECENT")
            + """
            let rows; const requests = [];
            async function api(route, options) { requests.push([route, options.query]); return {data:{revisions:rows}}; }
            """,
        )
        self.assertEqual(result["immediate"], 0)
        self.assertEqual(result["matches"], ["b" * 40, *([None] * 5), "b" * 40, "a" * 40, None, None, None])
        self.assertEqual(result["requests"], [["GET /api/revisions", "?limit=50&doc=notes"]] * 5)

    def test_each_changed_block_in_a_scoped_hunk_keeps_its_own_pair(self):
        result = self.evaluate(
            r"""
            const diff = "diff --git a/file b/file\r\n--- a/file\r\n+++ b/file\r\n@@ -8,4 +8,4 @@ heading\r\n" +
              " line 1\r\n-previous\r\n+next\r\n line 3\r\n--- literal\r\n+++ literal\r\n\\ No newline at end of file\r\n";
            const scope = {pin: 7, mode: "pin", source: "changes", hunks: 2, other: 3, diff, truncated: false};
            const whole = {id: "commit", truncated: true, diff: "unrelated!", scope};
            const lone = {...scope, mode:"commit", source:"inferred", other:0};
            console.log(JSON.stringify([
              inlineEdits(whole, "commit", 7),
              inlineEdits({id:"commit", truncated:false, diff, scope:lone}, "commit", 7),
              inlinePairs("@@ -1,0 +1 @@\n+new\n@@ -5 +6,0 @@\n-old\n", 2),
            ]));
            """,
            "inlinePairs",
            "inlineEdits",
        )
        expected = [{"before": "previous", "after": "next"}, {"before": "-- literal", "after": "++ literal"}]
        self.assertEqual(result, [expected, expected, [{"before": "", "after": "new"}, {"before": "old", "after": ""}]])

    def test_foreign_unscoped_incomplete_and_large_edits_are_not_previewed(self):
        result = self.evaluate(
            r"""
            const diff = "@@ -1 +1 @@\n-old\n+new\n";
            const scope = {pin:7, mode:"commit", source:"changes", hunks:1, other:0};
            const answer = {id:"expected", truncated:false, diff, scope};
            const refused = [
              {id:"another"}, {base:"range"}, {scope:null}, {truncated:true}, {diff:diff.slice(0,-5)},
              {diff:"not a patch"}, {diff:diff + "x".repeat(16384)}, {diff:diff.repeat(9), scope:{...scope,hunks:9}},
              ...[{pin:8}, {source:"none"}, {other:1}, {hunks:0}, {hunks:2}, {mode:"pin", truncated:true, diff}]
                .map((change) => ({scope:{...scope, ...change}}))
            ];
            console.log(JSON.stringify(refused.every(data => inlineEdits({...answer,...data}, "expected", 7) === null)));
            """,
            "inlinePairs",
            "inlineEdits",
        )
        self.assertTrue(result)

    def test_git_edit_follows_only_the_selected_words_and_rejects_deletion(self):
        result = self.evaluate(
            """
            const target = "the reference sample", before = "We compared the reference sample in May.";
            const after = "We compared the updated data in May.";
            const pair = {before, after};
            const phrase = "thequickbrownfoxjumpsoverthelazydog";
            console.log(JSON.stringify([
              changedQuotation(target,[pair]),
              changedQuotation(target,[{before,after:before.replace(target,"")}]),
              changedQuotation(target,[pair,pair]),
              changedQuotation(target,[{before:before+before,after}]),
              locateQuotation([phrase,phrase],phrase),
              locateQuotation([phrase+phrase],phrase),
              locateQuotation([phrase.slice(0,17),phrase.slice(17)],phrase),
              locateQuotation(["repeated"],"repeated"),
              locateContext(["near"+phrase],phrase)?.page,
              locateContext([phrase,phrase],phrase),
            ]));
            """,
            "searchFold",
            "readingText",
            "locateQuotation",
            "locateContext",
            "changedQuotation",
            "commonSubsequence",
            extra="\n".join((js_const("MAX_DIFF_CELLS"), js_const("SEARCH_BREAK"))),
        )
        self.assertEqual(result, ["theupdateddata", None, None, None, None, None, None, None, 1, None])

    def test_changed_words_are_marked_and_manuscript_text_remains_inert(self):
        markup = self.evaluate(
            r"""
            console.log(JSON.stringify(String(inlinePassages([
              {before: "평균 10% <img> 였다.", after: "평균 12% <img> 였다."},
              {before: "", after: "\\textbf{새 문장}\u202e"},
            ], true))));
            """,
            "inlinePassages",
            "markedPassage",
            "commonSubsequence",
            extra="\n".join((js_const("MAX_DIFF_CELLS"), js_esc(), js_markup(), js_hidden_chars())),
        )
        self.assertIn("평균 <mark>10</mark>% &lt;img&gt;", markup)
        self.assertIn("평균 <mark>12</mark>% &lt;img&gt;", markup)
        self.assertNotIn("<img>", markup)
        self.assertIn(r"\textbf{새 문장}", markup)
        self.assertIn("U+202E", markup)
        self.assertIn("핀 자리로 추정", markup)


class ScopedPassages(BrowserBase):
    """Read a real two-place commit from a badge with just its short reference."""

    def test_the_popover_shows_only_the_pins_own_edit(self):
        def git(*args):
            return subprocess.check_output(
                ["git", "-c", "user.name=Alice", "-c", "user.email=alice@example.com", *args],
                cwd=self.main.parent,
                text=True,
            ).strip()

        git("init", "-q")
        lines = self.main.read_text(encoding="utf-8").splitlines(keepends=True)
        lines[3] = "두 경로의 차이는 10%였다.\n"
        self.main.write_text("".join(lines), encoding="utf-8")
        git("add", "main.tex")
        git("commit", "-qm", "First version")
        lines[3] = "두 경로의 차이는 12%였다.\n"
        lines[14] = "A separate edit elsewhere in the manuscript.\n"
        self.main.write_text("".join(lines), encoding="utf-8")
        git("commit", "-qam", "Update rate and edit another section")
        author = actor(ALICE)
        ps.APP.people_directory.record(author)
        pin = add_pin(
            {"file": str(self.main), "page": 1, "lo": 4, "hi": 4, "note": "Check rate", "frac": [0.2, 0.22, 0.6, 0.04]},
            author,
        ).record["id"]
        close = {"ref": git("rev-parse", "--short=8", "HEAD"), "changes": [{"file": "main.tex", "lo": 4, "hi": 4}]}
        status, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/close", close))
        self.assertEqual(status, 200, body)
        page = self.open(0)
        page.click(f'.mark-jump[data-id="{pin}"]', timeout=5000)
        page.click(".mark-change", timeout=5000)
        page.wait_for_selector(".review-change-detail", timeout=5000)
        self.assertEqual(page.locator(".review-change-pair mark").all_text_contents(), ["10", "12"])
        self.assertNotIn("separate edit", page.inner_text(".mark-changes"))
        self.assertNotIn("diff --git", page.inner_text(".mark-changes"))
        self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
        page.click(".review-change-detail", timeout=5000)
        page.wait_for_selector("body.revision-open", timeout=5000)
        self.assertFalse(page.is_visible(".mark-review"))
