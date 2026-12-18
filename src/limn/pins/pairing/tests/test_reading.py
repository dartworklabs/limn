"""A document's files read in reading order with the LaTeX parser the assembly binds (spec §3: \\input and \\include
spliced where they stand, inputs named by a macro not followed; the 64-file and 4 MiB limits)."""

import dataclasses
from pathlib import Path

from limn.pins.application import latex_parser
from limn.pins.pairing.block_rules import FLOAT_ENVS
from limn.pins.pairing.model import TooLarge
from limn.pins.pairing.reading_service import FILES_MAX, TEXT_MAX, ReadDoc, Unreadable, read_document

PARSER = latex_parser()
PREAMBLE = "\\documentclass{article}\n\\begin{document}\n"
END = "\n\\end{document}\n"


def write(root: Path, rel: str, text: str) -> Path:
    """Write text to root/rel, making its folders."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def read(tmp_path: Path, main: Path) -> ReadDoc | TooLarge | Unreadable:
    """Read the document whose main file is main, in the tree tmp_path/paper with its state folder beside it."""
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    return read_document(main, tmp_path / "paper", state, FLOAT_ENVS, PARSER)


def placed(doc: ReadDoc | TooLarge | Unreadable) -> list[tuple[str, int, int, str]]:
    """Each block as (file, first line, last line, kind)."""
    assert isinstance(doc, ReadDoc), doc
    return [(b.file, b.lo, b.hi, b.kind) for b in doc.blocks]


def test_a_single_file_document_reads_its_body(tmp_path):
    main = write(
        tmp_path / "paper",
        "ms/main.tex",
        "\\documentclass{article}\n\\newcommand{\\x}{y}\n\\begin{document}\n\\section{One}\\label{s:one}\n"
        "Text with $a=b$.\n% a comment\n\n\\begin{itemize}\n\\item first\n\\end{itemize}\n\\end{document}\nAfter.\n",
    )
    doc = read(tmp_path, main)
    assert placed(doc) == [
        ("ms/main.tex", 4, 4, "heading"),
        ("ms/main.tex", 5, 5, "para"),
        ("ms/main.tex", 9, 9, "item"),
    ]
    assert isinstance(doc, ReadDoc)
    assert doc.blocks[0].level == 2
    assert doc.partial is False
    assert doc.lines["ms/main.tex"][4] == "Text with $a=b$."


def test_input_and_include_are_spliced_where_they_stand(tmp_path):
    root = tmp_path / "paper"
    write(root, "ms/sections/part.tex", "Part one.\n\nPart two.\n")
    write(root, "ms/sections/chap.tex", "\\section{Chapter}\nChapter text.\n")
    main = write(
        root,
        "ms/main.tex",
        PREAMBLE + "Before.\n\n\\input{sections/part}\n\nBetween.\n\\include{sections/chap}\nAfter." + END,
    )
    assert placed(read(tmp_path, main)) == [
        ("ms/main.tex", 3, 3, "para"),
        ("ms/sections/part.tex", 1, 1, "para"),
        ("ms/sections/part.tex", 3, 3, "para"),
        ("ms/main.tex", 7, 7, "para"),
        ("ms/sections/chap.tex", 1, 1, "heading"),
        ("ms/sections/chap.tex", 2, 2, "para"),
        ("ms/main.tex", 9, 9, "para"),
    ]


def test_an_input_in_the_preamble_or_inside_an_environment_is_not_spliced(tmp_path):
    root = tmp_path / "paper"
    write(root, "ms/macros.tex", "\\newcommand{\\q}{q}\n")
    write(root, "ms/plot.tex", "\\draw (0,0) -- (1,1);\n")
    main = write(
        root,
        "ms/main.tex",
        "\\documentclass{article}\n\\input{macros}\n\\begin{document}\nText.\n"
        "\\begin{figure}\n\\input{plot}\n\\end{figure}\n\\end{document}\n",
    )
    assert placed(read(tmp_path, main)) == [("ms/main.tex", 4, 4, "para"), ("ms/main.tex", 5, 7, "env")]


def test_an_input_named_by_a_macro_is_not_followed(tmp_path):
    root = tmp_path / "paper"
    write(root, "ms/part.tex", "Part.\n")
    main = write(root, "ms/main.tex", PREAMBLE + "\\newcommand{\\which}{part}\n\n\\input{\\which}\n\nText." + END)
    assert placed(read(tmp_path, main)) == [
        ("ms/main.tex", 3, 3, "para"),
        ("ms/main.tex", 5, 5, "para"),
        ("ms/main.tex", 7, 7, "para"),
    ]


def test_an_input_in_a_comment_or_iffalse_is_not_followed(tmp_path):
    root = tmp_path / "paper"
    write(root, "ms/part.tex", "Part.\n")
    main = write(root, "ms/main.tex", PREAMBLE + "% \\input{part}\n\\iffalse\n\\input{part}\n\\fi\nText." + END)
    doc = read(tmp_path, main)
    assert placed(doc) == [("ms/main.tex", 7, 7, "para")]


def test_a_file_is_scanned_for_its_inputs_once_however_many_lines_read_files(tmp_path):
    """Every input line of a file is found in one scan of it, not one scan per input line (PR #605 review: reading
    grew with the square of the input lines). A body reading one small file 300 times scans each of the two files
    once, and the file is spliced where it is first read."""
    root = tmp_path / "paper"
    write(root, "ms/part.tex", "Part.\n")
    main = write(root, "ms/main.tex", PREAMBLE + "Before.\n" + "\\input{part}\n" * 300 + "After." + END)
    scans: list[int] = []

    def by_line(lines, spans):
        scans.append(len(lines))
        return PARSER.input_names_by_line(lines, spans)

    state = tmp_path / "state"
    state.mkdir()
    parser = dataclasses.replace(PARSER, input_names_by_line=by_line)
    doc = read_document(main, root, state, FLOAT_ENVS, parser)
    assert placed(doc) == [
        ("ms/main.tex", 3, 3, "para"),
        ("ms/part.tex", 1, 1, "para"),
        ("ms/main.tex", 304, 304, "para"),
    ]
    assert len(scans) == 2  # main.tex, then part.tex once
    assert scans[1] == 1


def test_a_file_read_on_a_wrapper_s_own_line_comes_where_the_line_stands(tmp_path):
    """\\begin{abstract}\\input{abs} reads abs.tex before the abstract's next line, and \\input{more}\\end{quote} after
    the quote's text: the read file's blocks stand there, not after the paragraph that follows (PR #605 review)."""
    root = tmp_path / "paper"
    write(root, "ms/abs.tex", "Abstract text.\n")
    write(root, "ms/more.tex", "More text.\n")
    main = write(
        root,
        "ms/main.tex",
        PREAMBLE + "\\begin{abstract}\\input{abs}\nAfter it.\n\\end{abstract}\n"
        "\\begin{quote}\nQuoted.\n\\input{more}\\end{quote}" + END,
    )
    assert placed(read(tmp_path, main)) == [
        ("ms/abs.tex", 1, 1, "para"),
        ("ms/main.tex", 4, 4, "para"),
        ("ms/main.tex", 7, 7, "para"),
        ("ms/more.tex", 1, 1, "para"),
    ]


def test_an_input_cycle_is_read_once(tmp_path):
    root = tmp_path / "paper"
    write(root, "ms/a.tex", "In a.\n\n\\input{main}\n\n\\input{a}\n")
    main = write(root, "ms/main.tex", PREAMBLE + "In main.\n\n\\input{a}\n" + END)
    doc = read(tmp_path, main)
    assert placed(doc) == [("ms/main.tex", 3, 3, "para"), ("ms/a.tex", 1, 1, "para")]
    assert isinstance(doc, ReadDoc)
    assert len(doc.files) == 2


def test_a_file_outside_the_tree_is_not_read(tmp_path):
    write(tmp_path, "outside.tex", "Outside.\n")
    main = write(tmp_path / "paper", "main.tex", PREAMBLE + "Text.\n\n\\input{../outside}\n" + END)
    doc = read(tmp_path, main)
    assert placed(doc) == [("main.tex", 3, 3, "para")]
    assert isinstance(doc, ReadDoc)
    assert doc.partial is False


def test_the_65th_file_is_not_followed_and_the_answer_is_partial(tmp_path):
    root = tmp_path / "paper"
    for k in range(FILES_MAX):
        write(root, "ms/p%02d.tex" % k, "Part %d.\n" % k)
    inputs = "\n\n".join("\\input{p%02d}" % k for k in range(FILES_MAX))
    main = write(root, "ms/main.tex", PREAMBLE + inputs + END)
    doc = read(tmp_path, main)
    assert isinstance(doc, ReadDoc)
    assert doc.partial is True
    assert len(doc.files) == FILES_MAX
    read_files = {b.file for b in doc.blocks}
    assert "ms/p%02d.tex" % (FILES_MAX - 2) in read_files
    assert "ms/p%02d.tex" % (FILES_MAX - 1) not in read_files


def test_sixty_four_files_are_read_whole(tmp_path):
    root = tmp_path / "paper"
    for k in range(FILES_MAX - 1):
        write(root, "ms/p%02d.tex" % k, "Part %d.\n" % k)
    inputs = "\n\n".join("\\input{p%02d}" % k for k in range(FILES_MAX - 1))
    doc = read(tmp_path, write(root, "ms/main.tex", PREAMBLE + inputs + END))
    assert isinstance(doc, ReadDoc)
    assert doc.partial is False
    assert len(doc.files) == FILES_MAX


def test_more_than_4_mib_of_text_is_too_large(tmp_path):
    root = tmp_path / "paper"
    half = "x" * (TEXT_MAX // 2) + "\n"
    write(root, "ms/a.tex", half)
    write(root, "ms/b.tex", half)
    main = write(root, "ms/main.tex", PREAMBLE + "\\input{a}\n\n\\input{b}\n" + END)
    assert read(tmp_path, main) == TooLarge()
    single = write(root, "ms/one.tex", PREAMBLE + half + END)
    assert isinstance(read(tmp_path, single), ReadDoc)


def test_a_file_that_is_not_utf8_is_unreadable(tmp_path):
    root = tmp_path / "paper"
    (root / "ms").mkdir(parents=True)
    (root / "ms" / "bad.tex").write_bytes(b"caf\xe9\n")
    main = write(root, "ms/main.tex", PREAMBLE + "Text.\n\n\\input{bad}\n" + END)
    assert read(tmp_path, main) == Unreadable()
    lone = root / "ms" / "lone.tex"
    lone.write_bytes(b"\\begin{document}\ncaf\xe9\n\\end{document}\n")
    assert read(tmp_path, lone) == Unreadable()
    assert read(tmp_path, root / "ms" / "missing.tex") == Unreadable()


def test_an_input_chapter_without_a_document_body_is_read_whole(tmp_path):
    root = tmp_path / "paper"
    write(root, "ms/chap.tex", "\\chapter{One}\n\nChapter text.\n\\begin{equation}\nx\n\\end{equation}\n")
    main = write(root, "ms/main.tex", PREAMBLE + "\\include{chap}" + END)
    doc = read(tmp_path, main)
    assert placed(doc) == [
        ("ms/chap.tex", 1, 1, "heading"),
        ("ms/chap.tex", 3, 3, "para"),
        ("ms/chap.tex", 4, 6, "env"),
    ]
    assert isinstance(doc, ReadDoc)
    assert doc.blocks[0].level == 1


def test_headings_items_and_floats_come_from_the_parser(tmp_path):
    main = write(
        tmp_path / "paper",
        "main.tex",
        PREAMBLE + "\\part{P}\n\\subsubsection*{S}\n\\paragraph{Q} Run-in text.\n\\subparagraph{R}\n"
        "\\begin{enumerate}\n  \\item[a)] one\n\\end{enumerate}\n\\begin{table*}\nt\n\\end{table*}" + END,
    )
    doc = read(tmp_path, main)
    assert isinstance(doc, ReadDoc)
    assert [(b.kind, b.level) for b in doc.blocks[:4]] == [
        ("heading", 0),
        ("heading", 4),
        ("heading", 5),
        ("heading", 6),
    ]
    assert [(b.kind, b.env, b.floating) for b in doc.blocks[4:]] == [("item", None, False), ("env", "table", True)]


def test_identities_name_every_file_read(tmp_path):
    root = tmp_path / "paper"
    part = write(root, "ms/part.tex", "Part.\n")
    main = write(root, "ms/main.tex", PREAMBLE + "\\input{part}\n" + END)
    doc = read(tmp_path, main)
    assert isinstance(doc, ReadDoc)
    assert [Path(i.path) for i in doc.files] == [main.resolve(), part.resolve()]
    assert [i.size for i in doc.files] == [main.stat().st_size, part.stat().st_size]
    assert set(doc.lines) == {"ms/main.tex", "ms/part.tex"}
