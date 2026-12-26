r"""tex_code, tex_macros, tex_reader and tex_order: which words a line of LaTeX may print, and the order TeX reads the
lines in (docs/adr/0107-lines-by-reading-order.md D2, D4).

Each case is a manuscript a person would write and what TeX prints of it, read off by hand: a word that is printed and
missing here gets no line, and one that is not printed and stands here draws another word to its line.

Run: uv run pytest -q src/limn/platform/tests/test_tex_source.py
"""

import unicodedata

import pytest

from limn.platform.tex_order import ReadingOrder, reading_order
from limn.platform.tex_reader import exponents_first, folded
from limn.platform.word_laying import choices

from helpers_cpu import within_cpu


def order_of(*files: str) -> ReadingOrder:
    """The reading order of a build that opened main.tex, a.tex, b.tex and so on, in this order."""
    names = ["main.tex", "a.tex", "b.tex", "c.tex"]
    texts = {f"/copy/{name}": text.split("\n") for name, text in zip(names, files, strict=False)}
    return reading_order(dict(enumerate(texts, 1)), texts.get)


def printed(code: str, preamble: str = "") -> str:
    """The words of `code` in the body of a document, in the order they are read, "?" for what no text is known of."""
    order = order_of(f"\\documentclass{{article}}\n{preamble}\n\\begin{{document}}\n{code}\n\\end{{document}}")
    begins = order.begins
    assert begins is not None
    held = [atom for atom, place in enumerate(order.atoms.places) if place > begins]
    return " ".join(order.atoms.texts[atom] or "?" for atom in held)


@pytest.mark.parametrize(
    ("code", "words"),
    [
        ("Heat loss % not this", "heat loss"),
        ("5\\% loss % not this", "5 loss"),
        ("\\emph{Heat} loss", "heat loss"),
        ("caf\\'e na\\\"{\\i}ve", "cafe naive"),
        ("\\alpha", "α"),
        ("$\\mathbf{x}_i^2$", "x 2 i"),
        ("$a$$b$ stra\\ss e", "a b strasse"),  # the text goes on behind the second formula
        ("\\only<2>{heat} loss", "? heat loss"),
        ("\\label{sec:a}\\vspace{2cm}\\centering", ""),
        ("\\includegraphics[width=3cm]{plot}", "?"),
        ("\\href{https://example.com}{site}", "site"),
        ("\\verb|a % b| c", "a b c"),
        ("\\verb{a % b{ c", "a b c"),
        ("\\lstinline[language=C]{a % b} c", "a b c"),
        ("\\lstinline!a % b! c", "a b c"),
        ("\\mintinline{python}{a % b} c", "a b c"),
        ("\\url{https://a.example/b%20} d", "https a example b 20 d"),
        ("\\iffalse hidden \\fi shown", "shown"),
        ("\\iffalse hidden \\ifnum hidden \\fi hidden \\else shown \\fi too", "shown too"),
        ("\\iffalse hidden\nhidden\n\\fi shown", "shown"),
        ("\\ifdim 2pt>1pt shown\\fi", "shown"),
        ("\\ifnum\\value{page}=0 one\\else two\\fi", "one two"),
        ("\\ifx ab one\\else two\\fi", "one two"),
        ("shown \\endinput hidden\nhidden", "shown"),
        ("\\begin{comment}\nhidden\n\\end{comment}\nshown", "shown"),
        ("\\begin{tabular}{lcr} one & two \\\\[2pt] three & four \\end{tabular}", "one two three four"),
        ("\\item[Heat] loss", "? heat loss"),
        ("a \\footnote{air}mass", "a ? air mass"),
        ("\\unknowncommand", "?"),
        ("\\draw[thick] (0,0) -- (4,1);", "0 0 4 1"),  # the numbers may be a label too
        ("\\node at (0,1) {Heat};", "at 0 1 heat"),
        ("\\begin{column}{5cm} loss \\end{column}", "5cm loss"),
    ],
)
def test_a_line_may_print_what_it_says(code: str, words: str) -> None:
    """Comments, keys, sizes and code that is switched off print nothing; letters a command styles go on their word."""
    assert printed(code) == words


@pytest.mark.parametrize(
    ("definition", "call", "words"),
    [
        ("\\newcommand{\\co}{carbon dioxide}", "\\co{} rises", "carbon dioxide rises"),
        ("\\newcommand{\\two}[2]{#2 and #1}", "\\two{left}{right}", "right and left"),
        ("\\newcommand{\\ifwarm}[1]{if #1}", "\\ifwarm heat", "if heat"),  # no condition, though named like one
        ("\\newcommand{\\key}[1]{\\lstinline!loss #1! now}", "\\key{heat}", "loss heat now"),
        ("\\newcommand{\\opt}[2][usual]{#1 #2}", "\\opt{case} \\opt[rare]{case}", "usual case rare case"),
        ("\\def\\pair#1#2{#1 with #2}", "\\pair{one}{two}", "one with two"),
        ("\\newcommand{\\set}[2][\\emph{a]b}]{#1 #2}", "\\set{c}", "a b c"),
        ("\\NewDocumentCommand{\\doc}{o m}{#2}", "\\doc[hidden]{shown}", "shown"),
        ("\\NewDocumentCommand{\\doc}{s m}{\\emph{#2}}", "\\doc{one} \\doc*{two}", "one two"),
        ("\\NewDocumentCommand{\\doc}{O{usual} m}{#2 #1}", "\\doc{case} \\doc[rare]{case}", "case usual case rare"),
        ("\\providecommand{\\co}{one}", "\\co", "?"),  # a package may have given it a meaning before
        ("\\newcommand{\\co}{one}\n\\renewcommand{\\co}{two}", "\\co", "two"),
        ("\\expandafter\\def\\csname co\\endcsname{one}", "\\co", "one"),
        ("\\makeatletter\\@namedef{co}{one}\\makeatother", "\\co", "one"),
        ("\\DeclareMathOperator{\\ent}{ent}", "$\\ent x$", "ent x"),
        ("\\newtheorem{thm}{Theorem}", "\\begin{thm}[Euler]\nheat\n\\end{thm}", "theorem ? euler heat"),
        (
            "\\NewDocumentEnvironment{claim}{m}{Claim #1:}{Done.}",
            "\\begin{claim}{two} a \\end{claim}",
            "claim two a done",
        ),
        ("\\newcommand{\\outer}{\\inner{} end}\n\\newcommand{\\inner}{deep}", "\\outer", "deep end"),
        ("\\newenvironment{claim}{Claim:}{Done.}", "\\begin{claim}\nheat\n\\end{claim}", "claim heat done"),
        (
            "\\newenvironment{claim}{Claim:}{Done.}\\newenvironment{law}{Law. \\begin{claim}}{\\end{claim} So.}",
            "\\begin{law}\nheat\n\\end{law} flows",
            "law claim heat done so flows",
        ),
        (
            "\\newenvironment{claim}[1]{Claim #1:}{}\\newenvironment{law}{Law. \\begin{claim}}{\\end{claim}}",
            "\\begin{law}{two} heat \\end{law}",
            "law claim two heat",
        ),
        (
            "\\newenvironment{claim}[1]{Claim #1:}{}\\newenvironment{law}{Law. \\begin{claim}}{\\end{claim}}"
            "\\newenvironment{part}{Part. \\begin{law}}{\\end{law}}",
            "\\begin{part}{two} heat \\end{part}",
            "part law claim two heat",
        ),
        ("\\newenvironment{law}{Law. \\begin{unknown}}{\\end{unknown}}", "\\begin{law}heat\\end{law}", "law ? heat"),
        ("\\newenvironment{law}{\\begin{equation}}{\\end{equation}}", "\\begin{law}x\\end{law}", "x ?"),
        ("\\newenvironment{rows}{\\begin{tabular}}{\\end{tabular}}", "\\begin{rows}{lcr} heat \\end{rows}", "heat"),
        ("\\let\\old\\emph", "\\old{word}", "word"),
        ("\\newcommand{\\self}{again \\self}", "\\self", "again ?"),
    ],
)
def test_a_call_of_the_manuscripts_own_macro_prints_the_text_of_its_definition(
    definition: str, call: str, words: str
) -> None:
    """The words of a definition and of the arguments, in the order the definition puts them; a macro that calls itself is
    read once, and may print more."""
    assert printed(call, definition) == words


def test_the_text_of_a_macro_is_of_the_line_that_calls_it_and_is_known_as_lent() -> None:
    """A word that a definition holds is printed where the macro is called, and its own line is told beside that."""
    order = order_of("\\newcommand{\\co}{carbon}\n\\begin{document}\nheat\n\\co\n\\end{document}")
    (atom,) = [atom for atom in order.atoms.where["carbon"] if order.atoms.lent[atom]]
    assert order.lines[order.atoms.places[atom]] == 4


@pytest.mark.parametrize(
    ("definition", "name"),
    [
        ("", "verbatim"),
        ("\\DefineVerbatimEnvironment{code}{Verbatim}{}", "code"),
        ("\\lstnewenvironment{code}{}{}", "code"),
        ("\\newminted{python}{}", "pythoncode"),
        ("\\newenvironment{code}{\\small\\verbatim}{\\endverbatim}", "code"),
        ("", "smallverbatim"),
    ],
)
def test_the_lines_of_a_literal_environment_are_printed_as_they_are_written(definition: str, name: str) -> None:
    """A sign is no sign there, an \\end{document} ends nothing, and TeX may set all of it with the line it began at."""
    body = ["\\begin{%s}" % name, "a % \\iffalse", "\\end{document}", "\\end{%s}" % name, "b", "\\end{document}", "c"]
    order = order_of("\n".join([definition, "\\begin{document}", *body]))
    assert [line for line, literal in zip(order.lines, order.literal, strict=True) if literal] == [4, 5]
    texts = [order.atoms.texts[atom] for atom in order.atoms.between(3, len(order.lines)) if order.atoms.texts[atom]]
    assert (texts[0], texts[-1]) == ("a", "b")
    assert order.last(1, 3) == order.first(1, 6)


def test_a_sign_quotes_from_the_line_that_makes_it_do_so_to_the_line_that_ends_it() -> None:
    """Between two bars a comment's sign is text, until the bar is one again."""
    lines = ["\\MakeShortVerb{\\|}", "|a % b| c", "\\DeleteShortVerb{\\|}", "|a % b| c"]
    order = order_of("\n".join(lines))
    assert [order.atoms.texts[atom] for atom in order.atoms.between(1, 1)] == ["a", "b", "c"]
    assert [order.atoms.texts[atom] for atom in order.atoms.between(3, 3)] == ["a"]


def test_a_command_defined_as_a_verb_and_its_sign_quotes_up_to_that_sign() -> None:
    """The template of a Japanese society names \\verb| anew and shows the end of a document in its text: the document does
    not end there, and what stands behind it is read."""
    body = ["\\begin{document}", "a \\|\\end{document}| b % c", "\\|d % e| f", "\\end{document}", "g"]
    order = order_of("\n".join(["\\def\\|{\\verb|}", *body]))
    said = [[order.atoms.texts[at] for at in order.atoms.between(line, line)] for line in (2, 3, 5)]
    assert [[text for text in row if text] for row in said] == [["a", "end", "document", "b"], ["d", "e", "f"], []]


def test_a_word_that_a_comment_cuts_at_the_end_of_its_line_is_one() -> None:
    """TeX reads no space there, so the word is on both lines."""
    order = order_of("\\begin{document}\nheat%\ning loss%\n\\end{document}")
    assert [(order.atoms.texts[atom], order.atoms.places[atom] + 1) for atom in order.atoms.between(1, 2)] == [
        ("heating", 2),
        ("heating", 3),
        ("loss", 3),
    ]


def test_a_table_of_contents_may_hold_a_heading_in_its_short_form_or_whole() -> None:
    """The words of headings and captions are kept a second time, each form a text of its own: a class prints either."""
    order = order_of("\\begin{document}\n\\section[Short]{A long heading}\n\\caption{Walls}\n\\end{document}")
    assert order.listed.texts == ("short", "a", "long", "heading", "walls")
    assert order.listed.pieces == {0, 1, 4}


def test_the_words_of_a_caption_are_aside_and_the_text_around_it_is_one() -> None:
    """What stands before a caption or a footnote may be printed right before what stands behind it."""
    order = order_of("\\begin{document}\nbefore\\footnote{a note} after\n\\end{document}")
    where = {text: atoms[0] for text, atoms in order.atoms.where.items()}
    assert where["note"] in order.atoms.aside
    assert where["before"] not in order.atoms.aside and where["after"] not in order.atoms.aside
    assert where["before"] in order.atoms.before(where["after"])


def beside(code: str, after: str) -> set[str]:
    """What may be printed right before the one word `after` of a manuscript, by the words' texts."""
    atoms = order_of("\\begin{document}\n%s\n\\end{document}" % code).atoms
    (atom,) = atoms.where[after]
    near = {atoms.texts[at] for at in atoms.before(atom)} - {""}
    assert all(atom in atoms.after(at) for at in atoms.before(atom))
    return near


@pytest.mark.parametrize(
    ("code", "after", "near"),
    [
        ("we \\ifanon one\\else two\\fi{} go", "two", {"we", "one"}),
        ("we \\ifanon one\\else two\\fi{} go", "go", {"one", "two"}),
        ("we \\ifanon one\\fi{} go", "go", {"we", "one"}),
        ("we \\ifcase\\x one\\or two\\or three\\fi{} go", "three", {"we", "two"}),
        ("we \\ifcase\\x one\\or two\\else three\\fi{} go", "go", {"one", "two", "three"}),
        ("we \\ifnum\\x<3 one\\else \\ifodd\\x two\\fi{} go", "two", {"we", "one"}),
        ("we \\ifanon a \\ifdraft b\\fi{} c\\else d\\fi{} go", "d", {"we", "c"}),
        ("we \\ifthenelse{x}{one}{two} go \\fi{} on", "on", {"go"}),
        ("we \\ifdefempty\\x{one}{two} go \\fi{} on", "on", {"go"}),
        ("\\else we \\fi{} go", "go", {"we"}),
        ("\\newif\\ifanon we \\fi{} go", "go", {"we"}),
    ],
)
def test_the_branches_of_a_condition_are_printed_one_or_the_other(code: str, after: str, near: set[str]) -> None:
    """Behind an \\else stands what stood before the \\if, and behind the \\fi what ends any branch, or what stood before the
    \\if where no branch may be read."""
    assert beside(code, after) == near


def test_many_branches_are_read_without_going_back_over_them() -> None:
    """Each may stand before what comes behind the condition, and is noted for that once."""
    branches = "a\\or " * 40_000
    with within_cpu(SECONDS_MAX):
        order_of(f"\\begin{{document}}\n\\ifcase1 {branches}\\fi\n\\end{{document}}")


def test_the_same_words_in_both_branches_of_a_condition_are_told_both_lines() -> None:
    """Nothing on the page tells which of two branches was printed that say the same: that the first stands right behind
    the words before the condition makes it no likelier."""
    order = order_of("\\begin{document}\nwe see \\ifanon loss of heat\\else\nloss of heat\\fi\n\\end{document}")
    atoms = order.atoms
    pairs = [[(atom, 1.0) for atom in atoms.where[text]] for text in ["we", "see", "loss", "of", "heat"]]
    found, _ = choices(pairs, len(atoms.texts), lambda _, atom: atoms.before(atom))
    lines = [{line for _, line in order.named([atoms.places[atom] for atom in run])} for run in found]
    assert lines == [{2}, {2}, {2, 3}, {2, 3}, {2, 3}]


def test_the_lines_of_a_file_are_read_where_the_file_is_named() -> None:
    """An input stands between the text before the command that names it and the text behind that command."""
    order = order_of("\\begin{document}\none \\input{a} two\nthree\n\\end{document}", "inner\nlast")
    body = [atom for atom, text in enumerate(order.atoms.texts) if text]
    assert [order.atoms.texts[atom] for atom in body] == ["one", "inner", "last", "two", "three"]
    assert [(order.tags[place], order.lines[place]) for place in map(order.atoms.places.__getitem__, body)] == [
        (1, 2),
        (2, 1),
        (2, 2),
        (1, 2),
        (1, 3),
    ]
    first, last = order.first(1, 2), order.last(1, 2)
    assert first is not None and last is not None and last - first == 3  # the line is read to its end after the file
    assert order.reader(1, 2) == 2


@pytest.mark.parametrize("call", ["\\include{sub/a}", "\\input sub/a.tex", "\\import{./sub/}{a}", '\\input{"sub/a"}'])
def test_a_file_is_known_by_each_way_to_name_it(call: str) -> None:
    """With its folder in the name or beside it, with its ending or without."""
    texts = {"/copy/main.tex": ["one", call, "two"], "/copy/a.tex": ["not this"], "/copy/sub/a.tex": ["inner"]}
    order = reading_order(dict(enumerate(texts, 1)), texts.get)
    assert [order.atoms.texts[atom] for atom in order.atoms.between(0, 4)] == ["one", "inner", "two"]


def test_an_entry_of_the_bibliography_is_read_where_it_is_printed_and_a_package_defines_alone() -> None:
    """The .bbl of a build that keeps it stands at \\bibliography; what a .sty of the manuscript holds is not printed."""
    texts = {
        "/copy/main.tex": ["one \\own", "\\bibliography{refs}", "two"],
        "/copy/my.sty": ["\\newcommand{\\own}{mine}"],
    }
    texts["/copy/main.bbl"] = ["entry"]
    order = reading_order(dict(enumerate(texts, 1)), texts.get)
    assert [text for text in order.atoms.texts if text] == ["one", "mine", "entry", "two"]
    assert order.first(2, 1) is None


def test_a_line_that_names_a_file_is_named_once_though_it_is_read_in_two_parts() -> None:
    """The lines of places hold no line twice, and stand in the order they are read in."""
    order = order_of("\\begin{document}\none \\input{a} two\n\\end{document}", "inner")
    first, last = order.first(1, 2), order.last(1, 2)
    assert first is not None and last is not None
    assert order.named(range(first, last + 1)) == ((1, 2), (2, 1))


def test_what_closes_on_a_line_tells_the_line_it_was_opened_on() -> None:
    """The first line of an argument over several lines, of an environment, and of the line itself where nothing closes. A
    caption may be printed only as TeX reads on, so the line behind it is still one that may print it."""
    order = order_of("\\begin{document}\n\\caption{one\ntwo\nthree}\nfour\n\\begin{table}\nfive\n\\end{table}")
    opened = {line: order.lines[order.opened[place]] for place, line in enumerate(order.lines)}
    assert opened == {1: 1, 2: 2, 3: 3, 4: 2, 5: 2, 6: 6, 7: 7, 8: 6}


def test_a_paragraph_starts_behind_the_blank_line_above_it_and_goes_on_past_a_float() -> None:
    """A blank line inside a group that closes in the paragraph does not begin another."""
    order = order_of("one\n\ntwo\n\\footnote{three\n\nfour}\nfive\n\nsix")
    starts = {line: order.lines[order.starts[place]] for place, line in enumerate(order.lines)}
    assert starts[2] == 1 and starts[3] == 3 and starts[7] == 3 and starts[9] == 9


@pytest.mark.parametrize("text", ["到達できるエネルギー", "phương pháp", "naïve été", "원고의 첫 줄"])
def test_a_word_is_whole_whose_marks_are_typed_behind_their_letters(text: str) -> None:
    """A Mac hands out what is copied from a PDF so: a letter, and its voice mark or its accent as a sign of its own."""
    assert printed(unicodedata.normalize("NFD", text)) == printed(text) != ""


def test_a_file_is_known_whose_name_the_build_and_the_line_spell_with_other_letters() -> None:
    """One of them composed, the other taken apart, as two systems write the same name."""
    names = {1: "/c/main.tex", 2: "/c/" + unicodedata.normalize("NFD", "データ.tex")}
    order = reading_order(names, {names[1]: ["one", "\\input{データ}", "two"], names[2]: ["inner"]}.get)
    assert order.atoms.texts == ("one", "inner", "two")


def test_words_are_compared_without_case_accents_and_forms() -> None:
    """A ligature, a bold letter and an accent set apart are the letters a manuscript writes."""
    assert folded("Eﬃcient") == "efficient"
    assert folded("𝐱") == "x"
    assert folded("Café") == "cafe" == folded("Cafe\u0301")
    assert folded("한글") == "한글"
    assert folded("na\u0131\u0308ve \u0237") == "naive j"  # an accent stands on a letter without its dot


# Of the processor's time for a short manuscript (within_cpu): each of these took longer, most of them many times so.
SECONDS_MAX = 0.9


@pytest.mark.parametrize(
    ("code", "preamble"),
    [
        ("x", "\\def\\a{" * 4_000),
        ("x", "\\newcommand{\\a}{" * 2_500),
        ("x", "\\newcommand{\\a}[" * 2_500),
        ("x", "\\newenvironment{a}{" * 1_500 + "}{}" * 1_500),
        ("\\url{a " * 5_000, ""),
        ("\\cmidrule" + " \n" * 1_500 + "heat", ""),
    ],
    ids=["def", "newcommand", "option", "nested environments", "url", "blanks for a rule"],
)
def test_a_group_that_many_commands_open_and_none_closes_is_read_once(code: str, preamble: str) -> None:
    """The end of a group is looked for once, not from each command again, nor from each of the blanks before it."""
    with within_cpu(SECONDS_MAX):
        order_of(f"{preamble}\n\\begin{{document}}\n{code}\n\\end{{document}}")


def test_the_text_of_a_command_defined_deep_within_others_is_not_known() -> None:
    """It is not taken again for each text it stands in: what the command prints is left open."""

    def innermost(depth: int) -> str:
        """What the last of so many commands prints, each defined in the text of the one before it."""
        names = [f"\\q{letter}" for letter in "abcdefghijkl"[:depth]]
        return printed(names[-1], "".join(f"\\newcommand{{{name}}}{{" for name in names) + "deep" + "}" * depth)

    assert (innermost(8), innermost(9)) == ("deep", "?")


@pytest.mark.parametrize(
    "code",
    [
        "{" * 8_000 + "\\)" * 8_000,
        "\\begin{a}" * 8_000 + "\\end{b}" * 8_000,
        "{" * 30_000 + "\n" + "$x\n\n" * 1_500,
        "\\(" * 8_000 + "\\]" * 8_000,
        "\\end{q}" * 8_000 + "\\sw{a}{b} " * 8_000,
    ],
    ids=["groups", "environments", "formulas that a blank line ends", "formulas", "ends in a swapped call"],
)
def test_what_closes_is_found_without_a_search_through_all_that_is_open(code: str) -> None:
    """Thousands of groups that stay open cost each sign that closes nothing."""
    with within_cpu(SECONDS_MAX):
        printed(code, "\\newcommand{\\sw}[2]{#2 #1}")


def test_a_blank_line_ends_the_formulas_and_leaves_the_groups_around_them_open() -> None:
    """What closes behind it closes what was opened before the formula."""
    order = order_of("\\begin{document}\nx {\\emph{$a {b\n\nc}\nd}\n$e$}\nf}\n\\end{document}")
    assert [order.lines[place] for place in order.opened[1:8]] == [2, 3, 2, 2, 2, 7, 1]


@pytest.mark.parametrize(
    ("code", "read"),
    [
        ("$x_a^b$", "$x^b_a$"),
        ("$x_a ^b c$", "$x^b_a c$"),
        ("$x_{a_i^2}^{b_j^3} y$", "$x^{b^3_j}_{a^2_i} y$"),
        ("$x_\\alpha^\\beta y^2_i$", "$x^\\beta_\\alpha y^2_i$"),
        ("$x_a^b^c$", "$x^b^c_a$"),
        ("$x_a_b^c$", "$x_a^c_b$"),
        ("$x_{a^b y_c^d$", "$x_{a^b y_c^d$"),
        ("$x_\\{^\\} z$", "$x^\\}_\\{ z$"),
        ("a_b ^", "a_b ^"),
        ("a_", "a_"),
    ],
)
def test_an_exponent_is_read_before_the_index_it_is_written_behind(code: str, read: str) -> None:
    """So TeX prints them. Behind an index whose group ends on another line the code stays as it is."""
    assert exponents_first(code) == read


@pytest.mark.parametrize(
    "code",
    [
        "$x^2$ " + "x_a " * 80_000,
        "$" + "x_a^b " * 30_000 + "$",
        "$^2 " + "x_{" * 6_000 + "}" * 6_000 + "$",
        "$" + "x_{" * 3_000 + "}^2" * 3_000 + "$",
    ],
    ids=["indices", "indices with exponents", "nested indices", "nested with exponents"],
)
def test_the_indices_of_a_line_are_gone_through_once(code: str) -> None:
    """The line is not copied for each of them."""
    with within_cpu(SECONDS_MAX):
        exponents_first(code)


@pytest.mark.parametrize(
    ("code", "preamble"),
    [
        ("\\i " * 200_000, ""),
        ("\\a[" * 90_000, ""),
        ("\\begin{" + " " * 2_300 + "{", ""),
        ("x", "\\newenvironment{" + " " * 2_300 + "\\"),
        ("\\advance\\a" + " " * 18_000, ""),
        ("x", "\\newenvironment{a}[" * 18_000),
        ("x", "\\newtcblisting[" * 20_000),
        ("x", "\\documentclass[" * 20_000),
        ("\\bibliography[" * 25_000, ""),
        ("\\verb" + "\\verb".join(chr(0x4E00 + at) for at in range(10_000)), ""),
    ],
    ids=[
        "letters",
        "brackets",
        "the name of an environment",
        "a defined name",
        "a length",
        "options of a definition",
        "options of a listing",
        "options of a class",
        "options of a bibliography",
        "quotations",
    ],
)
def test_the_rest_of_a_line_is_not_read_again_for_each_command_of_it(code: str, preamble: str) -> None:
    """A command that something may follow does not look for its end through all the text behind it."""
    with within_cpu(SECONDS_MAX):
        order_of(f"{preamble}\n\\begin{{document}}\n{code}\n\\end{{document}}")


@pytest.mark.parametrize(
    ("code", "preamble"),
    [
        ("\\m " * 400, "\\newcommand{\\m}{" + "w " * 390 + "}"),
        ("\\sw{a}{b} x\\footnote{note}\n" * 14_000, "\\newcommand{\\sw}[2]{#2 #1}"),
        ("\\foo" + "{a}" * 6_000, ""),
        ("\\foo{" + "a={" * 9_000, ""),
    ],
    ids=["a long macro", "a macro that swaps its arguments", "groups behind a command", "keys in keys"],
)
def test_a_call_costs_what_it_prints(code: str, preamble: str) -> None:
    """Neither the text of its definition nor what was printed before is gone through again for each part of it."""
    with within_cpu(SECONDS_MAX):
        printed(code, preamble)


def test_a_file_that_is_read_twice_has_its_lines_under_both_its_numbers():
    """What stands on a line of the second reading is looked up by that one's number."""
    names = {1: "/copy/main.tex", 2: "/copy/a.tex", 3: "/copy/a.tex"}
    texts = {"/copy/main.tex": ["\\input{a}", "\\input{a}"], "/copy/a.tex": ["heat"]}
    source = reading_order(names, texts.get).source
    assert {tag: [*lines] for tag, lines in source.files.items()} == {1: texts[names[1]], 2: ["heat"], 3: ["heat"]}
    assert [*source.holding("heat")] == [(2, 1)]


def order_of_body(code: str, preamble: str = "") -> ReadingOrder:
    """The reading order of a document whose text is code, from its fourth line on."""
    return order_of(f"\\documentclass{{article}}\n{preamble}\n\\begin{{document}}\n{code}\n\\end{{document}}")


TWICE = "\\newcommand{\\d}[1]{#1 #1 #1 #1 #1 #1 #1 #1 #1 #1}"


@pytest.mark.parametrize(
    ("code", "preamble"),
    [
        ("\\m " * 20_000, "\\newcommand{\\m}{" + "w " * 390 + "}"),
        ("\\maketitle\n" * 2_000, "\\title{" + "word " * 5_000 + "}"),
        (("\\loop " + "w " * 50 + "\\repeat\n") * 1_500, ""),
        ("\\b", "\\newcommand{\\a}{" + "w " * 390 + "}\\newcommand{\\b}{" + "\\a " * 10_000 + "}"),
        ("\\sw{a}{" * 3_000 + "}" * 3_000, "\\newcommand{\\sw}[2]{#2 #1}"),
    ],
    ids=["a macro", "a title", "loops", "a macro of macros", "swaps in swaps"],
)
def test_what_a_manuscript_puts_in_again_and_again_ends_the_reading(code: str, preamble: str) -> None:
    """A few kilobytes may ask for millions of words. No order is told then, so that nobody is given a line by it."""
    with within_cpu(2 * SECONDS_MAX):
        assert not order_of_body(code, preamble).is_whole


def test_a_long_book_with_many_calls_is_read_whole() -> None:
    """What ends the reading is far beyond what a manuscript asks for: here 5,000 calls that print ten words each."""
    order = order_of_body("\\m text\n" * 5_000, "\\newcommand{\\m}{one two three four five six seven eight nine ten}")
    assert order.is_whole and len(order.atoms.texts) == 55_000


def test_a_call_that_prints_its_argument_again_and_again_counts_as_not_known() -> None:
    """Ten times an argument of ten words is told; ten times that is one call's text that nobody knows, on its line."""
    order = order_of_body("\\d{\\d{\\d{wall}}}\n" + "\\d{" * 9 + "wall" + "}" * 9 + "\nheat", TWICE)
    assert order.is_whole
    by_line = [[order.atoms.texts[atom] for atom in order.atoms.between(place, place)] for place in (3, 4, 5)]
    assert by_line[0] == ["wall"] * 1000
    assert len(by_line[1]) <= 1000 and "" in by_line[1]
    assert by_line[2] == ["heat"]


@pytest.mark.parametrize(
    ("code", "preamble"),
    [
        ("\\author{A \\maketitle wall", ""),
        ("\\a wall", "\\newcommand{\\a}[1][#1]{#1}"),
        ("\\a wall", "\\NewDocumentCommand{\\a}{O{#2}O{#1}}{#1 #2}"),
        ("\\begin{a}wall\\end{a}", "\\newenvironment{a}{\\begin{a}}{\\end{a}}"),
        (
            "\\begin{q0}wall\\end{q0}",
            "".join(f"\\newenvironment{{q{a}}}{{\\begin{{q{a + 9}}}}}{{\\end{{q{a + 9}}}}}\n" for a in range(3_000)),
        ),
        (
            "\\begin{qa}wall\\end{qa}",
            "".join(
                f"\\newenvironment{{q{a}}}{{\\begin{{q{b}}}}}{{\\end{{q{b}}}}}\n"
                for a, b in zip("abcdefghijklmnopqrstuvwxy", "bcdefghijklmnopqrstuvwxyz", strict=True)
            ),
        ),
    ],
    ids=["a title", "a default of itself", "defaults of each other", "an environment", "a long chain", "a chain"],
)
def test_what_puts_in_itself_ends(code: str, preamble: str) -> None:
    """TeX would not come to an end over it; the word beside it is read all the same."""
    assert "wall" in order_of_body(code, preamble).atoms.texts


@pytest.mark.parametrize(
    "defined",
    [
        "\\newcommand{\\x}[999999999999999999999999]{Claim}",
        "\\newcommand{\\x}[9999999999]{Claim}",
        "\\newcommand{\\x}[²]{Claim}",
        "\\newenvironment{y}[9999999999]{}{}\\newcommand{\\x}{Claim}",
        "\\NewDocumentCommand{\\x}{" + "m" * 1_200_000 + "}{Claim}",
        "\\NewDocumentCommand{\\x}{" + "O{a}" * 100_000 + "}{Claim}",
    ],
    ids=["more than a machine counts", "more than it holds", "no digit", "an environment", "xparse", "options"],
)
def test_a_command_takes_nine_arguments_at_most(defined):
    """TeX has no more. A count of more, or one that is no number, is read as any other text, and quickly."""
    with within_cpu(SECONDS_MAX):
        assert printed("\\x{} heat", defined) == "claim heat"


@pytest.mark.parametrize(
    "body",
    [
        "heat\n\\end{document}\ncold\n\\end{document}",
        "heat % \\end{document}\nwall\n\\end{document}\ncold \\end{document}",
        "heat \\verb|\\end{document}| wall\n\\end{document}\ncold \\end{document}",
        "heat\n\\begin{shown}\n\\end{document}\n\\end{shown}\nwall\n\\end{document}\ncold \\end{document}",
        "heat\n\\begin{shown}\n\\begin{document}\nx\n\\end{document}\n\\end{shown}\nwall\n\\end{document}\ncold \\end{document}",
        "heat\n\\end{document}\ncold \\begin{document} cold \\end{document}",
        "heat \\texttt{\\string\\end{document}}\nwall\n\\end{document}\ncold \\end{document}",
        "heat \\\\end{document}\nwall\n\\end{document}\ncold \\end{document}",
    ],
    ids=[
        "two",
        "a comment",
        "quoted in a line",
        "in a listing",
        "a document in a listing",
        "another below",
        "by its letters",
        "behind a line break",
    ],
)
def test_nothing_below_the_first_end_of_the_document_is_read(body):
    """TeX stops there. One in a comment, or quoted, ends nothing, and neither does one within an environment: TeX would
    not have built that, so it is shown there as it is written."""
    order = order_of(
        f"\\newcommand{{\\be}}{{\\begin{{equation}}}}\n\\begin{{filecontents}}{{a.tex}}\n\\begin{{document}}\n\\end{{document}}\n"
        f"\\end{{filecontents}}\n\\begin{{document}}\n{body}"
    )
    assert "cold" not in order.atoms.texts
    assert order.atoms.texts.count("heat") == 1 and order.atoms.texts.count("wall") == body.count("wall")


def test_a_document_whose_environments_are_not_told_ends_at_its_last_end():
    """One that a command of the manuscript's closes looks open to the end: then nothing says which end is the first."""
    order = order_of("\\begin{document}\n\\begin{equation}x\\ee\nheat\n\\end{document}\nwall\n\\end{document}")
    assert "wall" in order.atoms.texts


@pytest.mark.parametrize(
    ("code", "words"),
    [
        ("\\hyperref[sec:a]{heat} loss", "heat loss"),
        ("\\hyperref{http://x.y}{part}{name}{heat} loss", "heat loss"),
        (
            "\\normalcolor{heat} \\FloatBarrier{loss} \\allowdisplaybreaks{wall} \\allowdisplaybreaks[1]{air}",
            "heat loss wall air",
        ),
        ("\\pdfbookmark[1]{heat}{name} \\counterwithin{figure}{section} \\numberwithin{table}{section} loss", "loss"),
        ("\\cite{a} {\\em heat} \\ref{b} {loss} \\eqref{c}{wall}", "? heat ? loss ? wall"),
        ("\\footnotemark{heat} \\printbibliography {loss}", "? heat ? loss"),
        ("\\crefrange{a}{b}{heat} \\cites{a}{b} \\cites[3]{a}[4]{b} loss", "? heat ? ? 3 4 loss"),
        ("\\citetext{heat \\citealp{a}} loss", "? heat ? loss"),
        ("\\resizebox*{1cm}{!}{heat} loss", "heat loss"),
        ("\\cmidrule(lr){2-3} heat \\cmidrule[1pt](l{2pt}r){2-3} loss", "heat loss"),
    ],
    ids=[
        "a link to a label",
        "a link to an address",
        "switches",
        "two names",
        "a group behind a citation",
        "no argument",
        "two and more",
        "a text among citations",
        "a star",
        "a rule",
    ],
)
def test_a_command_prints_what_a_build_of_it_does(code, words):
    """What an argument prints is read, and a name or a length is not."""
    assert printed(code) == words


def test_the_code_of_a_sageblock_is_printed():
    """It is set as it is written, and run too; a sagesilent is only run."""
    code = "\\begin{sageblock}\nheat = 1\n\\end{sageblock}\n\\begin{sagesilent}\nloss = 2\n\\end{sagesilent}"
    assert "heat" in printed(code) and "loss" not in printed(code)


@pytest.mark.parametrize(
    ("preamble", "code", "words"),
    [
        ("\\newcommand{\\x}{heat}", "\\x\n\\renewcommand{\\x}{loss}\n\\x", "heat loss"),
        ("\\newcommand{\\x}{heat}\n\\renewcommand{\\x}{loss}", "\\x", "loss"),
        ("\\newcommand{\\x}{heat}", "\\x\n\\renewcommand{\\x}{loss}\\x\n\\x", "heat ? loss"),
        ("\\newcommand{\\x}{heat}", "\\x\n{\\renewcommand{\\x}{loss}\n\\x}\n\\x", "heat ? ?"),
        (
            "\\newcommand{\\x}{heat}",
            "\\x\n\\begin{center}\n\\renewcommand{\\x}{loss}\n\\x\n\\end{center}\n\\x",
            "heat ? ?",
        ),
        ("\\ifpdf\n\\newcommand{\\x}{heat}\n\\else\n\\newcommand{\\x}{loss}\n\\fi", "\\x wall", "? wall"),
        ("\\newcommand{\\x}{heat}\\newcommand{\\be}{\\renewcommand{\\x}{loss}}", "\\x\n\\be\n\\x", "? ? ?"),
        ("\\newcommand{\\x}{heat}\n\\newcommand{\\x}{heat}", "{\\x} \\x", "heat heat"),
        ("\\newcommand{\\x}{heat}\n\\providecommand{\\x}{loss}", "\\x", "heat"),
        ("\\let\\x\\relax\n\\newcommand{\\x}{heat}", "\\x", "heat"),
        ("\\newcommand{\\x}{heat}\n\\let\\old\\x\n\\renewcommand{\\x}{\\old{} loss}", "\\x", "heat loss"),
        (
            "\\newcommand{\\x}{heat}\n\\newcommand{\\y}{\\x{} loss}",
            "\\y\n\\renewcommand{\\x}{wall}\n\\y",
            "heat loss wall loss",
        ),
        ("\\newcommand{\\name}[1]{\\def\\x{of #1}}", "\\name{heat}\n\\x wall", "? wall"),
        ("\\newif\\ifwarm\n\\newcommand{\\x}{heat}", "\\x\n\\renewcommand{\\x}{loss}\n\\x", "heat loss"),
        ("\\newcommand{\\y}{\\x wall}\n\\newcommand{\\x}{heat}", "\\y", "heat wall"),
        ("", "\\x\n\\renewcommand{\\x}{loss}\n\\x", "? loss"),
        ("", "\\x\n{\\renewcommand{\\x}{loss}}\n\\x", "? ?"),
        ("", "\\ifnum 0=1\n\\renewcommand{\\x}{loss}\n\\fi\n\\x", "?"),
        ("\\let\\ifdraft\\iffalse", "heat loss", "heat loss"),
        ("\\let\\ifdraft=\\relax\n\\def\\x{heat}", "\\x", "heat"),
        ("\\ifx\\ifdraft\\iftrue\\fi\n\\ifdefined\\ifdraft\\fi\n\\def\\x{heat}", "\\x", "heat"),
        (
            "\\newenvironment{e}{Heat}{air}",
            "\\begin{e}\n\\end{e}\n\\renewenvironment{e}{Loss}{wall}\n\\begin{e}\n\\end{e}",
            "heat air loss wall",
        ),
        (
            "\\newenvironment{e}{Heat}{air}",
            "{\\renewenvironment{e}{Loss}{wall}}\n\\begin{e}\n cold\n\\end{e}",
            "? cold ?",
        ),
    ],
    ids=[
        "made anew in the text",
        "made anew above it",
        "on the line of the second",
        "in a group",
        "in an environment",
        "in a condition",
        "in the text of another",
        "the same twice",
        "provided too late",
        "let be nothing first",
        "kept under another name",
        "within the text of another",
        "of what another was given",
        "behind a new condition",
        "the text of another that is made first",
        "one of a package made anew",
        "one of a package made anew in a group",
        "one of a package made anew in a condition",
        "a condition that is let be another",
        "behind a condition that is let be nothing",
        "behind conditions on the names of others",
        "an environment",
        "an environment in a group",
    ],
)
def test_a_call_prints_the_definition_that_stands_before_it(preamble, code, words):
    """TeX takes the one it read last. Where that cannot be told from the code, the call prints something unknown on its
    line, never the text of a definition that does not hold there."""
    assert printed(code, preamble) == words


def test_the_definitions_of_other_files_stand_where_those_are_read():
    """A package is read where it is asked for, and a file at its \\input; one that nothing names may be read anywhere."""
    names = {1: "/copy/main.tex", 2: "/copy/own.sty", 3: "/copy/a.tex", 4: "/copy/b.tex"}
    main = [
        "\\usepackage{own}",
        "\\newcommand{\\y}{warm}",
        "\\begin{document}",
        "\\x \\y \\z",
        "\\input{a}",
        "\\x \\y \\z",
    ]
    texts = {
        "/copy/main.tex": [*main, "\\end{document}"],
        "/copy/own.sty": ["\\newcommand{\\x}{heat}", "\\newcommand{\\y}{cold}", "\\newcommand{\\z}{wall}"],
        "/copy/a.tex": ["\\renewcommand{\\x}{loss}"],
        "/copy/b.tex": ["\\renewcommand{\\z}{roof}"],
    }
    atoms = reading_order(names, texts.get).atoms
    assert [atoms.texts[at] for at, place in enumerate(atoms.places) if place in (3, 7)] == [
        *("heat", "warm", ""),
        *("loss", "warm", ""),
    ]


def test_a_style_file_that_the_record_names_first_is_read():
    """The record of a build numbers its files as TeX opened them, and its first may be one without a document."""
    texts = {"/copy/own.sty": ["\\newcommand{\\x}{heat}"], "/copy/main.tex": ["\\begin{document}", "\\x"]}
    atoms = reading_order({1: "/copy/own.sty", 2: "/copy/main.tex"}, texts.get).atoms
    assert atoms.texts[-1] == "heat"


def test_a_listing_of_the_manuscript_itself_defines_nothing_again():
    """TeX opens the file a second time to print its lines, and no line names it for that in a way that is known."""
    lines = ["\\begin{document}", "\\def\\x{heat}", "\\x", "\\listme", "\\x"]
    names = {1: "/copy/main.tex", 2: "/copy/main.tex"}
    atoms = reading_order(names, lambda _: lines).atoms
    assert [atoms.texts[at] for at, place in enumerate(atoms.places) if place in (2, 4)] == ["heat", "heat"]


def test_a_command_that_is_made_anew_again_and_again_is_looked_up_quickly():
    """The one before the call is found without going through the others."""
    lines = "\\renewcommand{\\x}{heat %d}\n\\y\n"
    with within_cpu(SECONDS_MAX):
        order = order_of_body(
            "".join(lines % at for at in range(4_000)), "\\newcommand{\\x}{}\\newcommand{\\y}{\\x wall}"
        )
    assert order.atoms.texts[-3:] == ("heat", "3999", "wall")


def told_of(order: ReadingOrder) -> str:
    """The atoms of a document's text: a word, or "?" for what a command prints that no line holds; "@ref" behind one that
    refers to something, "#" and the list of the page that a number counts, "/" and the list that the atom is of."""
    atoms = order.atoms
    counted = {atom: home for home, atom in atoms.labels.items()}
    out: list[str] = []
    for atom in atoms.between(3, len(order.lines) - 1):
        of = "@ref" if atom in atoms.refers else f"#{counted[atom]}" if atom in counted else ""
        out.append(f"{atoms.texts[atom] or '?'}{of}{f'/{home}' if (home := atoms.homes[atom]) else ''}")
    return " ".join(out)


def test_an_argument_that_is_printed_out_of_its_turn_keeps_its_note_and_its_references() -> None:
    """A macro that prints its second argument first moves what is in both."""
    swap = "\\newcommand{\\swap}[2]{#2 then #1}"
    order = order_of_body("\\swap{one\\footnote{a \\ref{a}}}{two\\footnote{b c}\\cite{b}}", swap)
    assert told_of(order) == "two ?#2 b/2 c/2 ?@ref then one ?#1 a/1 ?@ref/1"


def test_each_round_of_a_loop_has_a_note_of_its_own() -> None:
    """Its number is that of the round, and no word of the text around it is of a list."""
    order = order_of_body("\\loop\nround \\ref{a}\\footnote{note}\n\\repeat")
    rounds = told_of(order).removeprefix("? ").split(" round ")
    assert rounds[:3] == ["round ?@ref ?#1 note/1", "?@ref ?#2 note/2", "?@ref ?#3 note/3"]


def test_the_pictures_of_a_document_are_known_where_a_macro_moves_them_too() -> None:
    """A picture is told from the other commands that print what no line holds, also in an argument that is printed out of
    its turn."""
    swap = "\\newcommand{\\swap}[2]{#2 then #1}"
    order = order_of_body("one \\swap{\\includegraphics{a} two}{\\ref{b} three} \\includepdf{c}", swap)
    held = order.atoms.between(3, len(order.lines) - 1)
    told = ["picture" if atom in order.atoms.pictures else order.atoms.texts[atom] or "?" for atom in held]
    assert " ".join(told) == "one ? three then picture two picture"
