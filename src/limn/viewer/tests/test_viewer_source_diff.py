"""The changes view's source comparison marks the words that changed, and nothing else (docs/handbook/viewer.md §변경 보기)."""

import json
import re
import time
import unittest

from helpers import js_i18n, js_source_diff, run_node

HEAD = ["diff --git a/ms/main.tex b/ms/main.tex", "index 123..456 100644", "--- a/ms/main.tex", "+++ b/ms/main.tex"]


def evaluate(test: unittest.TestCase, expression: str, *args):
    """The value of a JavaScript expression over the served comparison; its arguments are `args[0]`, `args[1]`, ..."""
    out = run_node(
        "\n".join(
            [
                js_i18n(),
                js_source_diff(),
                f"const args={json.dumps(args)};",
                f"console.log(JSON.stringify({expression}));",
            ]
        )
    )
    if out is None:
        test.skipTest("node not available")
    return json.loads(out)


class ChangedWords(unittest.TestCase):
    """Which stretches of a hunk's removed and added lines are marked."""

    def marked(self, *rows: str) -> list[str]:
        """The marked words of each line of one hunk, one string per line, its stretches parted by a bar."""
        lines = [*HEAD, "@@ -3,9 +3,9 @@", *rows]
        marks = dict(evaluate(self, "[...changedWords(args[0])]", lines))
        first = len(HEAD) + 1
        self.assertFalse([line for line in marks if line < first], "a header line is marked")
        return ["|".join(row[1:][a:b] for a, b in marks.get(first + i, [])) for i, row in enumerate(rows)]

    def test_only_the_words_the_other_side_does_not_have_in_any_script(self):
        self.assertEqual(self.marked("-The trip took 15.", "+The trip took 16."), ["15", "16"])
        self.assertEqual(self.marked("-저수지는 수온이 낮다", "+저수지는 기온이 낮다"), ["수온이", "기온이"])

    def test_a_passage_wrapped_at_another_word_marks_nothing(self):
        rows = self.marked("-one two three", "-four five", "+one two", "+three four five")
        self.assertEqual(rows, ["", "", "", ""])

    def test_a_line_with_no_counterpart_or_no_word_in_common_marks_nothing(self):
        """All of it is the change, which the line's own sign and ground say."""
        self.assertEqual(self.marked("-alpha", "+gamma"), ["", ""])
        self.assertEqual(self.marked("-alpha beta", " kept"), ["", ""])
        self.assertEqual(self.marked("+alpha beta", " kept"), ["", ""])

    def test_a_removed_line_that_begins_with_two_dashes_is_text(self):
        """In a patch it reads `--- old`, as the line that names a file's old side does."""
        self.assertEqual(self.marked("--- old item", "+-- new item"), ["old", "new"])

    def test_the_last_line_of_a_file_without_a_final_line_end_is_compared_too(self):
        """Git says so on a line of its own under the text, between the removed lines and the added ones."""
        no_end = "\\ No newline at end of file"
        self.assertEqual(self.marked("-one two", no_end, "+one six", no_end), ["two", "", "six", ""])
        self.assertEqual(self.marked("-one two", no_end, "+one six"), ["two", "", "six"])
        self.assertEqual(self.marked("-one two", "+one six", no_end), ["two", "six", ""])

    def test_a_long_paragraph_marks_only_its_changed_words(self):
        """A paragraph is one line in many manuscripts: however long, two words changed far apart are two marks a side."""
        words = " ".join("the rate of the w%d is a w%d," % (i, i % 40) for i in range(300)).split(" ")
        edited = [*words]
        edited[1], edited[-3] = "load", "was"
        self.assertEqual(self.marked("-" + " ".join(words), "+" + " ".join(edited)), ["rate|is", "load|was"])

    def test_a_passage_too_long_to_compare_is_not_marked_and_leaves_the_next_one_its_marks(self):
        """Nothing in it says which of its words are the same; the passage after it is compared as ever."""
        rows = ["-" + "a b c " * 700, "+" + "c a d " * 700, " kept", "-The rate is 10 a day.", "+One rate is 12 a day."]
        self.assertEqual(self.marked(*rows), ["", "", "", "The|10", "One|12"])

    def test_a_long_rewrite_is_drawn_without_marks_rather_than_compared_for_seconds(self):
        rows = [sign + " ".join("w%d" % (i * step % 2999) for i in range(3000)) for sign, step in (("-", 7), ("+", 11))]
        started = time.monotonic()
        self.marked(*rows)
        self.assertLess(time.monotonic() - started, 5)


class DrawnPatch(unittest.TestCase):
    """What of a patch is drawn, and how."""

    def test_the_file_is_named_both_sides_are_numbered_and_what_repeats_is_left_out(self):
        hunks = ["@@ -3,2 +3,2 @@ intro", "-old text", "+new text", " kept", "@@ -40 +41 @@", " far", ""]
        drawn = evaluate(self, "String(renderRevisionDiff(args[0]))", "\n".join([*HEAD, *hunks]))
        lines = re.findall(r'<span class="rd-line rd-(\w+)"[^>]*>(.*?)(?=<span class="rd-line|$)', drawn)
        plain = [(kind, re.sub(r"<[^>]+>", "", body)) for kind, body in lines]
        self.assertEqual(
            plain,
            [
                ("file", "ms/main.tex"),
                ("hunk", ""),
                ("del", "3−old text"),
                ("add", "3+new text"),
                ("context", "4 kept"),
                ("hunk", ""),
                ("context", "41 far"),
            ],
        )
        self.assertEqual(re.findall(r"<mark>(.*?)</mark>", drawn), ["old", "new"])

    def test_what_only_git_says_stays_and_a_file_without_a_name_is_given_its_number(self):
        """The name is read from the header as git writes it: plain, or in quotes with each byte of 한 escaped."""
        patch = "\n".join(
            [
                "diff --git a/a.tex b/b.tex",
                "similarity index 100%",
                "rename from a.tex",
                "rename to b.tex",
                r'diff --git "a/\355\225\234.tex" "b/\355\225\234.tex"',
                "new file mode 100644",
                r'diff --git "a/\355\225\234.tex" b/c.tex',
                r'rename from "\355\225\234.tex"',
                "rename to c.tex",
                "diff --git unnamed",
                "",
            ]
        )
        drawn, names = evaluate(
            self, "[String(renderRevisionDiff(args[0])), revisionFiles(args[0]).map(f=>f.name)]", patch
        )
        for said in ("rename from a.tex", "rename to b.tex", "new file mode 100644", "rename from 한.tex"):
            self.assertIn(said, drawn)
        self.assertNotIn("similarity index", drawn)
        self.assertEqual(names, ["b.tex", "한.tex", "c.tex", "파일 4"])

    def test_a_folder_whose_name_ends_in_b_stays_in_the_file_name(self):
        """`part b/intro.tex` holds the ` b/` that parts the header's two sides."""
        patch = "diff --git a/part b/intro.tex b/part b/intro.tex\ndiff --git a/intro.tex b/intro.tex\n"
        drawn, names = evaluate(
            self, "[String(renderRevisionDiff(args[0])), revisionFiles(args[0]).map(f=>f.name)]", patch
        )
        self.assertEqual(names, ["part b/intro.tex", "intro.tex"])
        self.assertIn(">part b/intro.tex<", drawn)


if __name__ == "__main__":
    unittest.main()
