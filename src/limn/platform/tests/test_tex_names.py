"""Which files a LaTeX text asks for by name, and which of them TeX would have found first (limn.platform.tex_names).

Run: uv run pytest -q src/limn/platform/tests/test_tex_names.py
"""

import posixpath
import time
import unittest

from hypothesis import given, strategies as st

from limn.platform.tex_names import Asked, names_in, sought

from helpers_cpu import cpu_budget


class NamesIn(unittest.TestCase):
    """names_in: the names a text gives to commands that take a file."""

    def test_each_command_asks_for_its_kind_of_file(self):
        """A chapter, a package list with an option, a class, a style, a bibliography list, a picture and a plain
        \\input without braces are each asked for as what the command reads."""
        for text, wants, names in (
            (r"\input{ch/one}", "text", {"ch/one"}),
            (r"\input ch/two", "text", {"ch/two"}),
            (r"\IfFileExists{local.cfg}{}{}", "text", {"local.cfg"}),
            (r"\usepackage[a,b]{one, two}", "style", {"one", "two"}),
            (r"\documentclass[12pt]{house}", "class", {"house"}),
            (r"\bibliographystyle{plain}", "bst", {"plain"}),
            (r"\bibliography{refs,more}", "bib", {"refs", "more"}),
            (r"\includegraphics*[width=2cm]{pic}", "picture", {"pic"}),
            (r"\verbatiminput{run.dat}", "text", {"run.dat"}),
            (r"\ourfigure{plot}", "any", {"plot"}),
        ):
            with self.subTest(text=text):
                self.assertEqual({a.name for a in names_in(text).asked if a.wants == wants}, names)

    def test_what_stands_between_a_command_and_its_file_hides_no_name(self):
        """An option may hold commands, groups, brackets and line breaks, and a beamer picture an overlay; an argument
        before the name may hold a command. The name after them is asked for, and so is a file inside the option."""
        for text, name in (
            (r"\includegraphics[width=0.5\textwidth]{pic}", "pic"),
            (r"\includegraphics[width=\linewidth, trim={0 1cm 0 0}, clip]{pic}", "pic"),
            ("\\includegraphics[\n  width=\\columnwidth,\n  angle=90\n]%\n  {pic}", "pic"),
            (r"\includegraphics<2->[height=.3\paperheight]{pic}", "pic"),
            (r"\includegraphics[width=\dimexpr\textwidth-\foo[2]\relax]{pic}", "pic"),
            (r"\lstinputlisting[caption={See \ref{x} and \texttt{y}}]{code.py}", "code.py"),
            (r"\ourfigure{0.8\textwidth}{plot}", "plot"),
            (r"\begin{tabular}{l} [0, 1) \includegraphics[width=\textwidth]{pic}", "pic"),
            (r"\foo[extra=\input{more}]{x}", "more"),
            (r"\immediate\write18{python table.py}", "table.py"),
        ):
            with self.subTest(text=text):
                self.assertIn(name, {a.name for a in names_in(text).asked})

    def test_words_that_follow_a_command_at_a_distance_are_no_names(self):
        """A group after other text, or after a group that ended, is no argument of the command before it."""
        self.assertEqual(names_in(r"\foo and {pic}").asked, frozenset())
        self.assertEqual(names_in(r"{\foo} {pic} \\[2pt]{pic}").asked, frozenset())

    def test_a_declared_order_of_picture_suffixes_is_kept(self):
        """\\DeclareGraphicsExtensions names an order, and no file."""
        found = names_in("\\DeclareGraphicsExtensions{.png, .pdf}")
        self.assertEqual((found.suffixes, found.asked), (((".png", ".pdf"),), frozenset()))

    def test_the_folders_searched_are_kept_in_order(self):
        """\\graphicspath's folders come back in the order TeX tries them."""
        self.assertEqual(names_in(r"\graphicspath{{fig/new/}{fig/}}").folders, ("fig/new/", "fig/"))

    def test_what_asks_for_no_file_is_left_out(self):
        """A comment, a label, a citation, a reference and an absolute path name no file of the manuscript; a printed
        percent sign starts no comment."""
        self.assertEqual(names_in("% \\input{a}\n\\label{b}\\citep{c}\\ref{d}\\input{/etc/e}").asked, frozenset())
        self.assertIn(Asked("text", "f"), names_in("5\\% of \\input{f}").asked)

    def test_a_hostile_text_is_read_in_linear_time(self):
        """Half a megabyte of open braces, commands or an unended name takes no more than a normal text."""
        for text in (
            "{" * 500_000,
            "\\input{" * 70_000,
            "\\input " + "a" * 500_000,
            "\\a{b}" * 100_000,
            "\\a[" * 170_000,
            "\\a x" + "{b}" * 170_000,
            "\\a<" * 170_000,
            "\\" * 500_000,
        ):
            with self.subTest(text=text[:12]):
                start = time.process_time()
                names_in(text)
                self.assertLess(time.process_time() - start, cpu_budget(5))

    @given(st.text(alphabet="\\{}[]%,./ \nabinputgraphicsusepackage", max_size=200))
    def test_no_text_leads_out_of_the_manuscript(self, text):
        """Whatever the text says, a path sought is below the build root and is not one that was read."""
        read = {"a", "a.tex", "b/a.tex"}
        for folder, names in (sought([names_in(text)], "b", read, ["/tl/x.sty"]) or {}).items():
            for name in names:
                path = posixpath.join(folder, name)
                self.assertFalse(path.startswith(("/", "../")), path)
                self.assertNotIn(path, read)


class Sought(unittest.TestCase):
    """sought: the files that TeX would have read instead, had they been there."""

    def paths(self, text: str, read: set[str], elsewhere: tuple[str, ...] = (), run_folder: str = "") -> set[str]:
        """The sought files as paths below the root."""
        found = sought([names_in(text)], run_folder, read, elsewhere)
        assert found is not None
        return {posixpath.join(folder, name) for folder, names in found.items() for name in names}

    def test_only_what_comes_before_the_file_read_is_sought(self):
        """Of a picture's suffixes and folders those before the one printed count, and none after it."""
        got = self.paths(r"\graphicspath{{new/}{fig/}}\includegraphics{pic}", {"fig/pic.png"})
        self.assertLessEqual({"pic.pdf", "new/pic.pdf", "fig/pic.pdf", "pic.png", "new/pic.png"}, got)
        self.assertTrue(got.isdisjoint({"fig/pic.png", "fig/pic.jpg", "pic.jpg"}))

    def test_the_order_a_text_declares_takes_the_place_of_tex_s_own(self):
        """With .png declared before .pdf, the picture that was printed as .pdf would have been a .png, and no other."""
        got = self.paths(r"\DeclareGraphicsExtensions{.png,.pdf}\includegraphics{pic}", {"pic.pdf"})
        self.assertEqual(got, {"pic.png"})

    def test_more_paths_than_can_be_looked_for_are_not_listed(self):
        """400 folders times 400 names in a few kilobytes are millions of paths: the answer is that it is not known."""
        folders = "".join("{d%d/}" % i for i in range(400))
        text = r"\graphicspath{%s}" % folders + "".join(r"\ourfigure{a%d}" % i for i in range(400))
        start = time.process_time()
        self.assertIsNone(sought([names_in(text)], "", set(), ()))
        self.assertLess(time.process_time() - start, cpu_budget(3))

    def test_a_file_that_was_not_there_is_sought_beside_the_main_file(self):
        """An optional file read by nobody is sought where TeX ran, with .tex and as it is written."""
        self.assertEqual(
            self.paths(r"\InputIfFileExists{extra}{}{}", set(), run_folder="1st"), {"1st/extra.tex", "1st/extra"}
        )

    def test_a_package_of_the_distribution_is_sought_beside_the_main_file(self):
        """A local copy of a package TeX Live gave is found before it; a font file of TeX Live is not sought."""
        got = self.paths("", set(), ("/tl/tex/latex/base/size10.clo", "/tl/fonts/cmr10.tfm"), "1st")
        self.assertEqual(got, {"1st/size10.clo"})


if __name__ == "__main__":
    unittest.main()
