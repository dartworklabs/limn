"""Changes beside a review pin use the close's own commit and complete, attributable passages only."""

import json
import re
import subprocess
import unittest

from helpers import add_pin, extract_js_fn, jreq, js_const, js_esc, js_hidden_chars, js_i18n, js_markup, ps, run_node
from helpers_access import ALICE, actor, join_revision_workers
from helpers_browser import VIEWPORTS, BrowserBase, settle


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
              for (const ref of refs) {
                held = {id: 7, done_at: "2026-12-01 09:00:00", close_ref: ref};
                matches.push(await inlineCommit(reviewClose(held), doc));
              }
            }
            await check(old, "", "unknown", "#15 #26", latest + " " + old, "aaaaaaa bbbbbbb");
            const immediate = requests.length;
            await check("PR #26 (bbbbbbb)", "#15");
            await check("#26 (ccccccc)");  // no commit has this hash: the server's answer is the number's
            named = "c".repeat(40);  // a merge the list leaves out
            await check("#26 (ccccccc)", "#40", "#26 (eeeeeee)");
            again = "2026-12-01 10:00:00";  // the pin was closed again while its change was read
            await check("#40", "#26 (eeeeeee)", "#26 (ccccccc)");
            again = "";
            rows.push({id: "d".repeat(40), subject: "Merge pull request #50 from lab/after-#41"});
            await check("#41", "#41 (eeeeeee)");  // the row only mentions the number
            named = "d".repeat(40);
            await check("#41");
            rows.push({id: "b".repeat(39) + "c", subject: "Another (#26)"});
            await check("bbbbbbb", "#26");
            console.log(JSON.stringify({matches, immediate, requests}));
            """,
            "inlineCommit",
            "matchRevision",
            "referencedCommit",
            "reviewClose",
            "sameReviewClose",
            "withDocQuery",
            extra=js_const("REVISION_RECENT")
            + """
            let rows, held, named = "b".repeat(40), again = ""; const requests = [];
            async function api(route, options) {
              requests.push([route, options.query || options.id]);
              if (route === "GET /api/pins/{id}") return {data: {pin: again ? {...held, done_at: again} : held}};
              return {data: route === "GET /api/revisions" ? {revisions:rows} : {id:named}};
            }
            """,
        )
        self.assertEqual(result["immediate"], 0)
        self.assertEqual(
            result["matches"],
            [
                "b" * 40,
                *([None] * 5),
                "b" * 40,
                "a" * 40,
                "b" * 40,
                "c" * 40,
                "c" * 40,
                "c" * 40,
                None,
                None,
                "c" * 40,
                "c" * 40,
                "c" * 40,
                "d" * 40,
                None,
                None,
            ],
        )
        page = ["GET /api/revisions", "?limit=50&doc=notes"]
        asked = ["GET /api/revision-diff", "?pin=7&doc=notes"]
        # the hash an answer starts with ties it to the close already; a number does not, so the pin is read after it
        by_hash, by_number = [page, asked], [page, asked, ["GET /api/pins/{id}", 7]]
        self.assertEqual(
            result["requests"],
            [
                *(page, page),
                *by_number,
                *(by_hash + by_number + by_number),
                *(by_number + by_number + by_hash),
                *(by_number * 3),
                *(page, page),
            ],
        )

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
            "inlinePatch",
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
            "inlinePatch",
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
              {before: "예전 설명 그대로", after: "새로 쓴 글 그대로"},
            ], true))));
            """,
            "inlinePassages",
            "joinAcrossSpace",
            "markedPassage",
            "wordsSharedOnce",
            "wordsAlone",
            "commonSubsequence",
            extra="\n".join((js_const("MAX_DIFF_CELLS"), js_esc(), js_markup(), js_hidden_chars())),
        )
        self.assertIn("평균 <mark>10</mark>% &lt;img&gt;", markup)
        self.assertIn("평균 <mark>12</mark>% &lt;img&gt;", markup)
        self.assertNotIn("<img>", markup)
        self.assertIn(r"\textbf{새 문장}", markup)
        self.assertIn("U+202E", markup)
        self.assertIn("핀 자리로 추정", markup)
        # words changed side by side read as one run, the spaces between them marked too
        self.assertIn("<mark>예전 설명</mark> 그대로", markup)
        self.assertIn("<mark>새로 쓴 글</mark> 그대로", markup)

    def test_a_long_paragraph_marks_only_its_changed_words(self):
        """Two edits far apart in a paragraph written as one line of 480 words are the only words marked."""
        words = " ".join("the rate of the w%d is a w%d," % (i, i % 40) for i in range(60)).split(" ")
        edited = [*words]
        edited[1], edited[-3] = "load", "was"
        markup = self.evaluate(
            "console.log(JSON.stringify(String(inlinePassages([%s], false))));"
            % json.dumps({"before": " ".join(words), "after": " ".join(edited)}),
            "inlinePassages",
            "joinAcrossSpace",
            "markedPassage",
            "wordsSharedOnce",
            "wordsAlone",
            "commonSubsequence",
            extra="\n".join((js_const("MAX_DIFF_CELLS"), js_esc(), js_markup(), js_hidden_chars())),
        )
        self.assertEqual(re.findall("<mark>(.*?)</mark>", markup), ["rate", "is", "load", "was"])


class AssigneeWords(unittest.TestCase):
    """A thread's record of an assignee change is stored in Korean, as pins.md needs it, and read in the screen's language."""

    def test_the_record_is_read_in_the_screens_language_with_the_name_as_it_is(self):
        """The label and the agent are translated; a person's name is not, one that contains the word included. A reply that
        happens to start with the same words is somebody's text and stays whole."""
        entries = [
            {"ev": "assign", "text": "담당: 에이전트"},
            {"ev": "assign", "text": "담당: @에이전트 Kim"},
            {"ev": "reply", "text": "담당: 에이전트"},
            {"ev": "assign"},
        ]
        for lang, want in (
            ("en", ["Assignee: Agent", "Assignee: @에이전트 Kim", "담당: 에이전트", None]),
            ("ko", ["담당: 에이전트", "담당: @에이전트 Kim", "담당: 에이전트", None]),
        ):
            with self.subTest(lang=lang):
                out = run_node(
                    "\n".join(
                        [
                            js_i18n(lang),
                            extract_js_fn("eventWords"),
                            "console.log(JSON.stringify(%s.map(e=>eventWords(e).text??null)));"
                            % json.dumps(entries, ensure_ascii=False),
                        ]
                    )
                )
                if out is None:
                    self.skipTest("node not available")
                self.assertEqual(json.loads(out), want)


class ScopedPassages(BrowserBase):
    """Read a real two-place commit from a badge, and from its card, with just its short reference."""

    def git(self, *args):
        """Run git in the manuscript's folder as Alice and return what it printed."""
        return subprocess.check_output(
            ["git", "-c", "user.name=Alice", "-c", "user.email=alice@example.com", *args],
            cwd=self.main.parent,
            text=True,
        ).strip()

    def close_again(self, pin):
        """Another client reopens the pin and closes it with a second edit of its line (12% to 14%)."""
        status, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/reopen", {}))
        self.assertEqual(status, 200, body)
        text = self.main.read_text(encoding="utf-8")
        self.main.write_text(text.replace("차이는 12%", "차이는 14%"), encoding="utf-8")
        self.git("commit", "-qam", "Correct the rate again")
        close = {"ref": self.git("rev-parse", "--short=8", "HEAD"), "changes": [{"file": "main.tex", "lo": 4, "hi": 4}]}
        status, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/close", close))
        self.assertEqual(status, 200, body)

    def reviewed_pin(self, line=4, changed=4) -> int:
        """A pin on line, closed with a commit that changed line 4 and one far from it and named changed as the pin's edit;
        its id."""
        git = self.git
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
            {
                "file": str(self.main),
                "page": 1,
                "lo": line,
                "hi": line,
                "note": "Check rate",
                "frac": [0.2, 0.22, 0.6, 0.04],
            },
            author,
        ).record["id"]
        changes = [{"file": "main.tex", "lo": changed, "hi": changed}]
        close = {"ref": git("rev-parse", "--short=8", "HEAD"), "changes": changes}
        status, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/close", close))
        self.assertEqual(status, 200, body)
        return pin

    def merged_pull_request(self) -> tuple[str, str]:
        """A history whose list leaves out pull request #42: its branch corrects line 4 and ends on a commit outside the
        manuscript, main left the document alone, and a later commit edits line 6. Returns the merge and that last commit
        of the branch."""
        git = self.git
        git("init", "-q", "-b", "main")
        text = self.main.read_text(encoding="utf-8").splitlines(keepends=True)
        text[3] = "두 경로의 차이는 10%였다.\n"
        self.main.write_text("".join(text), encoding="utf-8")
        git("add", "main.tex")
        git("commit", "-qm", "First version")
        git("checkout", "-q", "-b", "topic")
        text[3] = "두 경로의 차이는 12%였다.\n"
        self.main.write_text("".join(text), encoding="utf-8")
        git("commit", "-qam", "Update rate")
        (self.main.parent / "notes.txt").write_text("rates\n", encoding="utf-8")
        git("add", "notes.txt")
        git("commit", "-qm", "Keep notes")
        tip = git("rev-parse", "HEAD")
        git("checkout", "-q", "main")
        git("merge", "-q", "--no-ff", "-m", "Merge pull request #42 from lab/topic", "topic")
        merge = git("rev-parse", "HEAD")
        text[5] = "A later edit beside the pin.\n"
        self.main.write_text("".join(text), encoding="utf-8")
        git("commit", "-qam", "Edit another line")
        return merge, tip

    def open_change_of(self, ref: str):
        """Close a pin on line 4 with ref, see the rate's correction on its card and then in the full comparison, and
        never the later edit. Returns the page, on that comparison."""
        author = actor(ALICE)
        ps.APP.people_directory.record(author)
        place = {"file": str(self.main), "page": 1, "lo": 4, "hi": 4, "note": "Check rate"}
        pin = add_pin({**place, "frac": [0.2, 0.22, 0.6, 0.04]}, author).record["id"]
        close = {"ref": ref, "changes": [{"file": "main.tex", "lo": 4, "hi": 4}]}
        status, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/close", close))
        self.assertEqual(status, 200, body)
        page = self.open(0)
        page.click(f'.mark-jump[data-id="{pin}"]', timeout=5000)
        page.click(".mark-change", timeout=5000)
        page.wait_for_selector(".review-change-detail", timeout=5000)
        self.assertEqual(page.locator(".review-change-pair mark").all_text_contents(), ["10", "12"])
        page.click(".review-change-detail")
        page.wait_for_selector("#revision-diff .rd-add", timeout=10000)
        self.assertIn("12%", page.locator("#revision-diff .rd-add").inner_text())
        self.assertNotIn("A later edit", page.locator("#revision-diff").inner_text())
        page.wait_for_function("!document.querySelector('#revision-pin').hidden", timeout=5000)
        return page

    def test_a_pin_closed_with_its_branchs_last_commit_shows_the_merge(self):
        """A close names its pull request and the branch's last commit, which touched no manuscript file and so is in no
        list. The number still finds the merge on the card and in the full comparison, not the later commit nearby -
        with the short hash and with the whole one."""
        _, tip = self.merged_pull_request()
        for hash_ in (tip[:7], tip):
            with self.subTest(length=len(hash_)):
                page = self.open_change_of(f"PR #42 ({hash_})")
                self.assertEqual(page.locator("#revision-commits .rc-row.in").count(), 0)

    def test_a_pin_closed_with_a_merge_shows_what_it_brought(self):
        """The list leaves out a merge of a branch while main left the document alone. A pin closed with its short hash
        still shows its change on the card, and the full comparison opens that merge, not the later commit beside it."""
        merge, _ = self.merged_pull_request()
        page = self.open_change_of(f"PR #42 ({merge[:7]})")
        self.assertEqual(page.locator("#revision-commits .rc-row.in").count(), 0)  # no listed commit is painted for it
        compare = page.locator("#revision-range [data-range=from]")
        self.assertFalse(compare.is_visible())  # the server takes listed commits only as a comparison's ends
        # a row opens its comparison PDF: let that job end before the folders of the test go
        with page.expect_response(lambda r: r.request.method == "POST" and "/api/revision-build" in r.url):
            page.locator("#revision-commits .rc-row").first.click()
        compare.wait_for(state="visible", timeout=5000)
        join_revision_workers(self)

    def test_the_popover_shows_only_the_pins_own_edit(self):
        """[변경 보기] in a mark's note: the changed words of this pin's place alone, and the full comparison one press on."""
        pin = self.reviewed_pin()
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

    def test_a_card_shows_its_pins_own_edit_and_keeps_it_through_a_redraw(self):
        """[변경 보기] on a review card opens this pin's edit under the thread, on a mouse and on a phone; the manuscript stays
        on screen. The list's own redraw keeps it without reading again, a second press folds it, and the full comparison is
        one press on."""
        pin = self.reviewed_pin()
        for name in ("desktop 1440x900", "phone 390x844"):
            with self.subTest(device=name):
                page = self.open(0, **VIEWPORTS[name])
                reads = []
                page.on("request", lambda request, seen=reads: seen.append(request.url))
                page.evaluate("setSide(true); selectSection('review'); drawPins()")
                settle(page)
                card = page.locator(f'#review-pins .pin[data-id="{pin}"]')
                if name.startswith("phone"):
                    card.locator(".sum").click(timeout=5000)
                    settle(page)
                button = card.locator("[data-act=card-change]")
                self.assertEqual(button.get_attribute("aria-expanded"), "false")
                button.click(timeout=5000)
                card.locator(".card-changes .review-change-detail").wait_for(timeout=5000)
                self.assertEqual(card.locator(".review-change-pair mark").all_text_contents(), ["10", "12"])
                self.assertNotIn("separate edit", card.locator(".card-changes").inner_text())
                self.assertEqual(button.get_attribute("aria-expanded"), "true")
                self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
                read = len([url for url in reads if "/api/revision" in url])
                self.assertGreater(read, 0)
                page.evaluate("async () => {await loadPins(); drawPins();}")
                settle(page)
                self.assertEqual(card.locator(".review-change-pair mark").all_text_contents(), ["10", "12"])
                self.assertEqual(len([url for url in reads if "/api/revision" in url]), read)
                button.click(timeout=5000)
                self.assertEqual(card.locator(".card-changes").count(), 0)
                button.click(timeout=5000)
                card.locator(".review-change-detail").click(timeout=5000)
                page.wait_for_selector("body.revision-open", timeout=5000)
                page.context.close()

    def test_a_card_never_keeps_the_change_of_an_earlier_close(self):
        """Another client reopened the pin and closed it with another edit between two list reads: the open comparison becomes
        the new close's, which is the one [확인] confirms. The first read may be over or still running when that comes."""
        pin = self.reviewed_pin()
        marks = "#review-pins .review-change-pair mark"
        hold = """() => {const whole = window.fetch; let held = false;
          window.fetch = (...call) => {
            if (held || !String(call[0]).includes('/api/revision')) return whole(...call);
            held = true;
            return new Promise((resolve) => {window.releaseChange = () => resolve(whole(...call));});
          };}"""
        for running, words in ((False, ["12", "14"]), (True, ["12", "14"])):
            with self.subTest(running=running):
                page = self.open(0)
                page.evaluate("clearInterval(LIGHT_TIMER); setSide(true); selectSection('review'); drawPins()")
                settle(page)
                if running:
                    page.evaluate(hold)
                page.click(f'#review-pins .pin[data-id="{pin}"] [data-act=card-change]', timeout=5000)
                if running:
                    page.wait_for_function("typeof window.releaseChange === 'function'", timeout=5000)
                    status, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/reopen", {}))
                    self.assertEqual(status, 200, body)
                    close = {
                        "ref": self.git("rev-parse", "--short=8", "HEAD"),
                        "changes": [{"file": "main.tex", "lo": 4, "hi": 4}],
                    }
                    status, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/close", close))
                    self.assertEqual(status, 200, body)
                else:
                    page.wait_for_selector("#review-pins .review-change-detail", timeout=5000)
                    self.assertEqual(page.locator(marks).all_text_contents(), ["10", "12"])
                    self.close_again(pin)
                page.evaluate("async () => {await loadPins(); drawPins();}")
                if running:
                    page.evaluate("window.releaseChange()")
                page.wait_for_function(
                    "([sel, words]) => JSON.stringify([...document.querySelectorAll(sel)].map(e => e.textContent)) === words",
                    arg=[marks, json.dumps(words, separators=(",", ":"))],
                    timeout=5000,
                )
                page.context.close()

    def test_the_full_comparison_opens_when_the_commit_did_not_touch_the_pins_line(self):
        """The commit changed a place far from the pin's line: the comparison is drawn and stands at the nearest line."""
        pin = self.reviewed_pin(line=9, changed=15)
        page = self.open(0)
        page.evaluate("id => {showChange(id);}", pin)
        page.wait_for_function(
            "REVISION_VIEW.sourceCommit&&document.querySelectorAll('#revision-diff .rd-line').length>0", timeout=8000
        )
        settle(page)
        self.assertIn("A separate edit elsewhere", page.inner_text("#revision-diff .rd-add"))
        self.assertNotIn("읽지 못했습니다", page.inner_text("#revision-diff"))

    def test_a_change_read_while_its_card_was_away_is_read_again(self):
        """The comparison is still being read when the list shows another section: it is not painted into a card nobody sees,
        and is read when the card is back, rather than staying at 'reading'."""
        pin = self.reviewed_pin()
        page = self.open(0)
        page.evaluate("setSide(true); selectSection('review'); drawPins()")
        settle(page)
        page.evaluate(
            """() => {const whole = window.fetch; let held = false;
              window.fetch = (...call) => {
                if (held || !String(call[0]).includes('/api/revision')) return whole(...call);
                held = true;
                return new Promise((resolve) => {window.releaseChange = () => resolve(whole(...call));});
              };}"""
        )
        page.click(f'#review-pins .pin[data-id="{pin}"] [data-act=card-change]', timeout=5000)
        page.wait_for_function("typeof window.releaseChange === 'function'", timeout=5000)
        page.evaluate("selectSection('done'); drawPins()")
        page.evaluate("window.releaseChange()")
        settle(page)
        page.evaluate("selectSection('review'); drawPins()")
        page.wait_for_selector("#review-pins .card-changes .review-change-detail", timeout=5000)
        self.assertEqual(page.locator("#review-pins .review-change-pair mark").all_text_contents(), ["10", "12"])
