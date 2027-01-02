"""What pins.md says of the translation pairs (PairService.md_facts, spec §7 and §11): drawn from memory only, a place
only for an open line pin of a linked pair's document whose anchor stands on the lines the alignment read."""

from __future__ import annotations

from limn.pins.model import parse_pin
from limn.pins.pairing.model import PairLine, PinId
from limn.pins.pairing.service import Aligned, Unreadable

from .test_service import Tree


def pin(pid, doc, rel, lo, hi, root, **extra):
    """A stored line pin of doc on root/rel lines lo..hi."""
    record = {"id": pid, "doc": doc, "file": str(root / rel), "file_rel": rel, "lo": lo, "hi": hi, "note": "n"}
    record.update(extra)
    return parse_pin(record)


def always(pin, lines):
    """Every anchor stands."""
    return True


def test_no_pair_declared_answers_none(tmp_path):
    tree = Tree(tmp_path)
    tree.pairs = []
    assert tree.service().md_facts([], always) is None


def test_a_linked_pair_with_a_fresh_alignment_places_its_open_line_pins(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    assert isinstance(service.aligned(tree.pairs[0]), Aligned)
    facts = service.md_facts([pin(7, "ms", "kr/sec.tex", 1, 1, tree.root)], always)
    assert facts is not None
    # aligned by an ask, but its lag list is computed by the maintenance run's refresh alone: pending
    assert facts.lines[0] == PairLine("ms", "ms", "en", "en", True, None, False, "pending")
    assert facts.lines[1].places_pending is True  # the second pair was never computed
    place = facts.places[PinId(7)]
    assert place.doc == "en"
    assert [(r.file, r.lo, r.hi) for r in place.place.ranges] == [("en/sec.tex", 1, 1)]


def test_a_pin_that_followed_its_text_has_the_place_of_its_file_now(tmp_path):
    """A release before 0.8.4 left the name below the manuscript folder as it was when a file was renamed."""
    tree = Tree(tmp_path)
    service = tree.service()
    service.aligned(tree.pairs[0])
    for left_behind in ("kr/old name.tex", "sec.tex"):  # the second: the file went into the folder kr
        facts = service.md_facts([pin(7, "ms", "kr/sec.tex", 1, 1, tree.root, file_rel=left_behind)], always)
        assert facts is not None and [r.file for r in facts.places[PinId(7)].place.ranges] == ["en/sec.tex"]


def test_a_pin_whose_anchor_does_not_stand_gets_no_place(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    service.aligned(tree.pairs[0])
    seen = []

    def stands(p, lines):
        """Record the lines asked about and say the anchor does not stand."""
        seen.append(lines)
        return False

    facts = service.md_facts([pin(7, "ms", "kr/sec.tex", 1, 1, tree.root)], stands)
    assert facts is not None and facts.places == {}
    assert seen and seen[0][0].startswith("Gamma")


def test_a_region_pin_a_closed_pin_and_a_pin_of_an_unpaired_document_get_no_place(tmp_path):
    tree = Tree(tmp_path)
    tree.pairs = tree.pairs[:1]
    service = tree.service()
    service.aligned(tree.pairs[0])
    region = parse_pin({"id": 1, "doc": "ms", "file": None, "pdf": "/x.pdf", "page": 1, "frac": [0, 0, 1, 1]})
    done = pin(2, "ms", "kr/sec.tex", 1, 1, tree.root, done=True)
    review = pin(3, "ms", "kr/sec.tex", 1, 1, tree.root, done=True, review=True)
    unpaired = pin(4, "a", "a/main.tex", 3, 3, tree.root)
    facts = service.md_facts([region, done, review, unpaired], always)
    assert facts is not None and facts.places == {}


def test_an_unlinked_pair_has_no_places(tmp_path):
    tree = Tree(tmp_path)
    (tree.state / "pairs.json").write_text(
        '{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false}}}', encoding="utf-8"
    )
    service = tree.service()
    service.aligned(tree.pairs[0])
    facts = service.md_facts([pin(7, "ms", "kr/sec.tex", 1, 1, tree.root)], always)
    assert facts is not None
    assert facts.lines[0].linked is False and facts.lines[0].places_pending is False
    assert facts.places == {}


def test_md_facts_never_reads_a_manuscript_file(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    service.aligned(tree.pairs[0])
    (tree.root / "kr" / "sec.tex").write_text("Edited.\n", encoding="utf-8")
    before = len(tree.reads)
    facts = service.md_facts([pin(7, "ms", "kr/sec.tex", 1, 1, tree.root)], always)
    assert len(tree.reads) == before
    assert facts is not None and facts.lines[0].places_pending is True and facts.places == {}


def test_an_unreadable_document_file_does_not_stop_the_pins_md_write(tmp_path):
    tree = Tree(tmp_path)
    (tree.root / "en" / "sec.tex").write_bytes(b"\xff\xfe not text\n")
    service = tree.service()
    service.refresh()
    assert service.aligned(tree.pairs[0]) == Unreadable()
    facts = service.md_facts([pin(7, "ms", "kr/sec.tex", 1, 1, tree.root)], always)
    assert facts is not None
    assert facts.lines[0].places_pending is True and facts.places == {}


def test_a_link_about_to_be_written_is_the_one_drawn(tmp_path):
    from limn.pins.pairing.link_parse import parse_links

    tree = Tree(tmp_path)
    service = tree.service()
    service.aligned(tree.pairs[0])
    off = parse_links(b'{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false}}}')
    facts = service.md_facts([pin(7, "ms", "kr/sec.tex", 1, 1, tree.root)], always, off)
    assert facts is not None and facts.lines[0].linked is False and facts.places == {}


def test_watched_names_every_file_both_documents_read(tmp_path):
    tree = Tree(tmp_path)
    service = tree.service()
    assert {tree.kr, tree.en, tree.a, tree.b} <= service.watched()
    service.refresh()
    watched = service.watched()
    assert {tree.root / "kr" / "sec.tex", tree.root / "en" / "sec.tex"} <= {p.resolve() for p in watched}
