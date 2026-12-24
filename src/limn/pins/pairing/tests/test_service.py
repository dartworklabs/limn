"""This run's pair memory (spec §3 기억): one alignment per pair, keyed by the identities of the files both documents
read, computed once for asks that come together, and answered from memory only while a stat says it is about today's
files."""

from __future__ import annotations

import dataclasses
import os
import threading
import time
from pathlib import Path

from limn.pins.application import latex_parser
from limn.pins.pairing.block_rules import FLOAT_ENVS
from limn.pins.pairing.reading_service import LatexParser, Unreadable
from limn.pins.pairing.service import Aligned, PairDocs, PairService
from limn.runtime.documents import Doc, PairDecl, RunPaths

HEAD = "\\documentclass{article}\n\\begin{document}\n"
TAIL = "\n\\end{document}\n"


def write(path: Path, text: str) -> Path:
    """Write text to path, making its folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Tree:
    """A manuscript tree with two made-up pairs: ms -> en (each main file reads one section file) and a -> b."""

    def __init__(self, tmp: Path) -> None:
        """Write the four documents under tmp/paper with the state folder tmp/state."""
        self.root = tmp / "paper"
        self.state = tmp / "state"
        self.state.mkdir()
        write(self.root / "kr" / "sec.tex", "Gamma $x=1$ \\cite{k1} ref 42.\n\nDelta $y=2$ \\cite{k2}.\n")
        write(self.root / "en" / "sec.tex", "Gamma words $x=1$ \\cite{k1} 42.\n\nDelta more $y=2$ \\cite{k2}.\n")
        self.kr = write(self.root / "kr" / "main.tex", HEAD + "\\section{One}\\label{s:one}\n\\input{sec}\n" + TAIL)
        self.en = write(self.root / "en" / "main.tex", HEAD + "\\section{One}\\label{s:one}\n\\input{sec}\n" + TAIL)
        self.a = write(self.root / "a" / "main.tex", HEAD + "Alpha $z=3$ \\cite{q}.\n" + TAIL)
        self.b = write(self.root / "b" / "main.tex", HEAD + "Alpha too $z=3$ \\cite{q}.\n" + TAIL)
        paths = RunPaths(self.root, self.kr, self.state)
        self.docs = {
            key: Doc(key, key, "tex", main.parent, main, paths=paths)
            for key, main in (("ms", self.kr), ("en", self.en), ("a", self.a), ("b", self.b))
        }
        self.pairs = [
            PairDocs(PairDecl("ms", "en"), self.docs["ms"], self.docs["en"]),
            PairDocs(PairDecl("a", "b"), self.docs["a"], self.docs["b"]),
        ]
        self.reads: list[int] = []
        self.gate: threading.Event | None = None

    def parser(self) -> LatexParser:
        """The assembly's LaTeX parser, counting each file read (one candidate_lines call a file) and, while gate is
        set, waiting on it before each read."""
        real = latex_parser()

        def candidate_lines(lines):
            """Count a file read, wait for the gate when there is one, then answer as the real parser."""
            self.reads.append(len(lines))
            if self.gate is not None:
                assert self.gate.wait(10)
            return real.candidate_lines(lines)

        return dataclasses.replace(real, candidate_lines=candidate_lines)

    def service(self, links: Path | None = None) -> PairService:
        """A PairService over the two pairs."""
        return PairService(
            lambda: self.pairs,
            lambda: links or self.state / "pairs.json",
            lambda: self.root,
            lambda: self.state,
            lambda: FLOAT_ENVS,
            self.parser(),
            time.monotonic,
        )


def bump(path: Path, *, size: bool = False, inode: bool = False) -> None:
    """Change path's mtime (one second later), its size (a byte more) or its inode (replace it with a copy)."""
    if size:
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    elif inode:
        copy = path.with_name(path.name + ".new")
        copy.write_bytes(path.read_bytes())
        os.replace(copy, path)
    else:
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def test_the_second_ask_reads_no_file(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    first = service.aligned(tree.pairs[0])
    assert isinstance(first, Aligned)
    assert len(tree.reads) == 4
    assert service.aligned(tree.pairs[0]) is first
    assert len(tree.reads) == 4


def test_a_changed_mtime_size_or_inode_computes_again(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    pair = tree.pairs[0]
    service.aligned(pair)
    for path in (tree.kr, tree.root / "en" / "sec.tex"):
        for change in ({}, {"size": True}, {"inode": True}):
            before = len(tree.reads)
            bump(path, **change)
            service.aligned(pair)
            assert len(tree.reads) == before + 4, (path, change)
            service.aligned(pair)
            assert len(tree.reads) == before + 4


def test_a_file_that_appears_where_an_input_named_one_computes_again(tmp_path):
    tree = Tree(tmp_path)
    write(tree.root / "en" / "extra", "Plain words.\n")
    tree.en.write_text(HEAD + "\\section{One}\\label{s:one}\n\\input{sec}\n\\input{extra}\n" + TAIL, encoding="utf-8")
    service = tree.service()
    pair = tree.pairs[0]
    service.aligned(pair)
    before = len(tree.reads)
    service.aligned(pair)
    assert len(tree.reads) == before
    write(tree.root / "en" / "extra.tex", "Words TeX now reads first.\n")
    again = service.aligned(pair)
    assert len(tree.reads) > before
    assert isinstance(again, Aligned)
    assert "en/extra.tex" in again.translation.lines


def test_one_result_is_kept_per_pair(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    first = service.aligned(tree.pairs[0])
    other = service.aligned(tree.pairs[1])
    assert service.aligned(tree.pairs[0]) is first
    assert service.aligned(tree.pairs[1]) is other
    bump(tree.en)
    renewed = service.aligned(tree.pairs[0])
    assert renewed is not first
    assert service.remembered(tree.pairs[0]) is renewed
    assert service.aligned(tree.pairs[1]) is other


def test_two_asks_at_once_wait_for_one_computation(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    tree.gate = threading.Event()
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(service.aligned(tree.pairs[0]))) for _ in range(2)]
    for thread in threads:
        thread.start()
    time.sleep(0.2)
    tree.gate.set()
    for thread in threads:
        thread.join(10)
    assert len(answers) == 2 and answers[0] is answers[1]
    assert len(tree.reads) == 4


def test_remembered_never_computes_and_answers_none_after_an_edit(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    pair = tree.pairs[0]
    assert service.remembered(pair) is None
    assert tree.reads == []
    result = service.aligned(pair)
    assert service.remembered(pair) is result
    before = len(tree.reads)
    bump(tree.root / "kr" / "sec.tex", size=True)
    assert service.remembered(pair) is None
    assert len(tree.reads) == before


def test_rev_changes_with_the_link_the_identities_and_nothing_else(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    pair = tree.pairs[0]
    service.aligned(pair)
    rev = service.rev(pair)
    assert len(rev) == 12 and int(rev, 16) >= 0
    assert service.rev(pair) == rev
    service.aligned(pair)
    assert service.rev(pair) == rev
    links = tree.state / "pairs.json"
    links.write_text('{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false}}}', encoding="utf-8")
    off = service.rev(pair)
    assert off != rev
    links.unlink()
    assert service.rev(pair) == rev
    bump(tree.en)
    service.aligned(pair)
    assert service.rev(pair) not in (rev, off)


def test_pair_for_names_the_pair_of_either_key(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    assert service.pair_for("ms") is tree.pairs[0]
    assert service.pair_for("en") is tree.pairs[0]
    assert service.pair_for("b") is tree.pairs[1]
    assert service.pair_for("zz") is None


def test_the_link_file_is_read_again_only_when_its_stat_changes(tmp_path):
    """Asks of the link while pairs.json stays as it is reuse its last parse; a replaced file is read at the next ask,
    and a missing one is looked for each time."""
    from unittest import mock

    from limn.pins.pairing import service as pair_service

    tree = Tree(tmp_path)
    links = tree.state / "pairs.json"
    service = tree.service(links)
    with mock.patch.object(pair_service, "read_links", wraps=pair_service.read_links) as reads:
        assert service.link(tree.pairs[0]).linked is True
        assert reads.call_count == 1  # missing: read (and found missing) each time
        assert service.link(tree.pairs[0]).linked is True
        assert reads.call_count == 2
        write(links, '{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false}}}\n')
        for _ in range(3):
            assert service.link(tree.pairs[0]).linked is False
        assert reads.call_count == 3
        replaced = tree.state / "pairs.json.new"
        write(replaced, '{"format": "limn-pairs/1", "links": {"ms=en": {"linked": true}}}\n')
        os.replace(replaced, links)
        assert service.link(tree.pairs[0]).linked is True
        assert service.brief("ms") is not None and service.brief("en") is not None
        assert reads.call_count == 4


def test_a_link_file_whose_mode_alone_changes_is_read_again(tmp_path):
    """A change of mode keeps the device, inode, size and modification time but not the mode and the ctime: a link
    file that can no longer be opened reads as unlinked and unreadable at once, not as its last parse."""
    import pytest

    if os.geteuid() == 0:
        pytest.skip("root opens a file whatever its mode")
    tree = Tree(tmp_path)
    links = write(tree.state / "pairs.json", '{"format": "limn-pairs/1", "links": {"ms=en": {"linked": true}}}\n')
    service = tree.service(links)
    assert service.link(tree.pairs[0]).linked is True
    links.chmod(0)
    try:
        value = service.link(tree.pairs[0])
    finally:
        links.chmod(0o600)
    assert (value.linked, value.error) == (False, "unreadable")
    assert service.link(tree.pairs[0]).linked is True


def test_an_input_link_pointed_at_another_file_computes_again(tmp_path):
    """An \\input name that is a symlink: pointing it at another file changes what the document reads, though the
    file it pointed at is unchanged."""
    tree = Tree(tmp_path)
    kr = tree.root / "kr"
    write(kr / "old.tex", "Old words $x=1$ \\cite{k1}.\n")
    write(kr / "new.tex", "New words $y=2$ \\cite{k2}.\n")
    (kr / "sec.tex").unlink()
    (kr / "sec.tex").symlink_to("old.tex")
    service = tree.service()
    pair = tree.pairs[0]
    first = service.aligned(pair)
    assert isinstance(first, Aligned) and "kr/old.tex" in first.source.lines
    (kr / "sec.tex").unlink()
    (kr / "sec.tex").symlink_to("new.tex")
    again = service.aligned(pair)
    assert isinstance(again, Aligned)
    assert "kr/new.tex" in again.source.lines and "kr/old.tex" not in again.source.lines


def test_a_second_input_name_of_a_file_read_already_is_remembered_too(tmp_path):
    """Two \\input names that lead to one file: the file is read once, yet both names are what the document reads, so
    pointing the second name elsewhere computes again."""
    tree = Tree(tmp_path)
    kr = tree.root / "kr"
    write(kr / "shared.tex", "Shared words $x=1$ \\cite{k1}.\n")
    write(kr / "other.tex", "Other words $y=2$ \\cite{k2}.\n")
    (kr / "a.tex").symlink_to("shared.tex")
    (kr / "b.tex").symlink_to("shared.tex")
    tree.kr.write_text(HEAD + "\\section{One}\\label{s:one}\n\\input{a}\n\n\\input{b}\n" + TAIL, encoding="utf-8")
    service = tree.service()
    pair = tree.pairs[0]
    first = service.aligned(pair)
    assert isinstance(first, Aligned) and "kr/other.tex" not in first.source.lines
    (kr / "b.tex").unlink()
    (kr / "b.tex").symlink_to("other.tex")
    again = service.aligned(pair)
    assert isinstance(again, Aligned) and "kr/other.tex" in again.source.lines


def test_pair_rev_changes_when_an_input_name_leads_to_another_file_read_already(tmp_path):
    """Spec §8: pair_rev follows what the remembered result is about. \\input{a}, \\input{x} and \\input{b} with x a link
    to a read a, then the text, then b; pointing x at b reads b before the text - the same files, unchanged, in the
    same first-read order, yet another document - so pair_rev changes with the name that now leads elsewhere."""
    tree = Tree(tmp_path)
    kr = tree.root / "kr"
    write(kr / "a.tex", "Alpha words $x=1$ \\cite{k1}.\n")
    write(kr / "b.tex", "Beta words $y=2$ \\cite{k2}.\n")
    (kr / "x.tex").symlink_to("a.tex")
    body = "\\input{a}\n\nMiddle text 7.\n\n\\input{x}\n\nEnd text 8.\n\n\\input{b}\n"
    tree.kr.write_text(HEAD + body + TAIL, encoding="utf-8")
    service = tree.service()
    pair = tree.pairs[0]
    first = service.aligned(pair)
    files, before = service._memory[pair.decl.key].files, service.rev(pair)
    (kr / "x.tex").unlink()
    (kr / "x.tex").symlink_to("b.tex")
    again = service.aligned(pair)
    assert isinstance(first, Aligned) and isinstance(again, Aligned)
    assert service._memory[pair.decl.key].files == files
    assert service.rev(pair) != before


def test_a_name_read_many_times_is_remembered_once(tmp_path):
    """The same \\input written many times leads to one file by one name: the remembered names hold it once, so a
    document that repeats an \\input does not make each today-check longer by every repeat."""
    tree = Tree(tmp_path)
    tree.kr.write_text(HEAD + "\\section{One}\\label{s:one}\n" + "\\input{sec}\n\n" * 50 + TAIL, encoding="utf-8")
    service = tree.service()
    pair = tree.pairs[0]
    assert isinstance(service.aligned(pair), Aligned)
    reached = service._memory[pair.decl.key].reached
    assert len(reached) == len(set(reached)) == 4


def test_a_main_file_that_was_gone_is_aligned_as_soon_as_it_is_back(tmp_path):
    """An editor or a checkout that deletes a main file and writes it again: the failure an ask in between was answered
    is not kept once the file is there, whichever side it was."""
    tree = Tree(tmp_path)
    service = tree.service()
    pair = tree.pairs[0]
    for main in (tree.kr, tree.en):
        text = main.read_text(encoding="utf-8")
        main.unlink()
        assert service.aligned(pair) == Unreadable()
        reads = len(tree.reads)
        assert service.aligned(pair) == Unreadable()
        assert len(tree.reads) == reads  # while it is gone the failure is answered from memory
        write(main, text)
        assert isinstance(service.aligned(pair), Aligned)
