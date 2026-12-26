"""What a damaged record in a document's state folder costs: the one field that is wrong, never the server's answers, the
next build or the rest of the record."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from limn.builds import (
    build_history_store,
    document_store,
    freshness_queries,
    hold_store,
    page_folder_store,
    page_validity,
    warm,
)
from limn.builds.build_history_parse import parsed_builds
from limn.builds.queries import position_basis
from limn.runtime.documents import Doc, RunPaths

BUILD = "pages-20260101000000"
HALF = "\ud800"  # half a surrogate pair: json reads and writes it, and UTF-8 has no bytes for it
HUGE = 10**400  # json reads it as an integer; no float holds it


def short(value: object) -> str:
    """A name for a parametrized case that a terminal can show."""
    return ascii(value)[:20]


@pytest.fixture
def doc(tmp_path: Path) -> Doc:
    """A LaTeX document whose state folder has the pages of one build on screen and no record yet."""
    main = tmp_path / "main.tex"
    main.write_text("text", encoding="utf-8")
    doc = Doc("ms", "본문", "tex", tmp_path, main, paths=RunPaths(tmp_path, main, tmp_path / "state"))
    (doc.dir / BUILD).mkdir(parents=True)
    (doc.dir / BUILD / "page-1.png").write_bytes(b"image")
    (doc.dir / "pages.cur").write_text(BUILD, encoding="utf-8")
    return doc


def write_history(doc: Doc, builds: object, last: object = None) -> None:
    """Store a history of these builds and this last result, escaped as json writes any text."""
    (doc.dir / "builds.json").write_text(json.dumps({"seq": 1, "builds": builds, "last": last}), encoding="utf-8")


@pytest.mark.parametrize("stamp", ["nan", "inf", "-inf", "1e400", "9" * 5000, "", "x"], ids=short)
def test_a_marker_that_is_no_time_is_unknown(doc, stamp):
    """built_src_mtime.txt with a number that no JSON can carry is as good as absent."""
    (doc.dir / "built_src_mtime.txt").write_text(stamp, encoding="utf-8")
    assert document_store.read_built_src_mtime(doc) is None


@pytest.mark.parametrize(
    ("field", "wrong"),
    [
        ("src_mtime", "yesterday"),
        ("src_mtime", True),
        ("src_mtime", float("nan")),
        ("src_mtime", HUGE),
        ("src_hash", 5),
        ("src_hash", HALF),
        ("seq", "1"),
        ("finished_at", [HALF]),
        ("later", {"deep": [HALF]}),
    ],
    ids=short,
)
def test_one_wrong_field_of_a_build_costs_that_field_alone(doc, field, wrong):
    """The build keeps its place, its name and what else it recorded, through a write as well."""
    row = {
        "build": BUILD,
        "seq": 1,
        "src_mtime": 5.5,
        "src_hash": "h",
        "finished_at": "t",
        "note": "of another version",
    }
    write_history(doc, [{**row, field: wrong}])
    kept = {key: value for key, value in row.items() if key != field}
    assert build_history_store.load_builds(doc)["by"] == {BUILD: kept}
    build_history_store.record_build(doc, {"state": "ok"}, {"build": "pages-20260101000001", "src_mtime": 6.0})
    assert build_history_store.load_builds(doc)["builds"][0] == kept


def test_a_time_no_float_holds_does_not_stop_a_comparison(doc):
    """A pick asks for the baseline of its build and for the builds of the same source."""
    write_history(doc, [{"build": BUILD, "src_mtime": HUGE}])
    (doc.dir / "built_src_mtime.txt").write_text("7.5", encoding="utf-8")
    assert freshness_queries.build_ref_mtime(doc, BUILD) == 7.5
    history = build_history_store.load_builds(doc)["by"]
    assert position_basis(BUILD, history, None, None).built_src_mtime is None


@pytest.mark.parametrize("field", ["finished_at", "started_at", "log_tail", "head"])
def test_half_a_character_in_the_last_result_leaves_the_state_answerable(doc, field):
    """The state restored at startup is what GET /api/build and /api/meta answer."""
    write_history(doc, [{"build": BUILD}], {"state": "fail", "elapsed_s": 2.0, field: HALF})
    build_history_store.seed_builds(doc, doc.dir)
    status = document_store.state_snapshot(doc)
    assert (status["state"], status["last_s"]) == ("fail", 2.0)
    json.dumps(status, ensure_ascii=False, allow_nan=False).encode("utf-8")


def test_an_error_or_a_pull_that_no_answer_can_carry_is_left_out(doc):
    """Of the last result's errors the good ones stay, in their order; a pull is whole or none."""
    good = {"line": 3, "msg": "Undefined control sequence."}
    errors = [good, {"line": 1, "msg": HALF}, {"line": True, "msg": "x"}, {"msg": "no line"}, 7]
    write_history(doc, [{"build": BUILD}], {"state": "fail", "errors": errors, "pull": {"state": HALF}})
    build_history_store.seed_builds(doc, doc.dir)
    status = document_store.state_snapshot(doc)
    assert status["errors"] == [good, {"line": None, "msg": "no line"}]
    assert status["pull"] is None


def test_the_order_of_builds_survives_a_row_that_names_none():
    """A row without the name of a page folder is no build; the others stay where they are."""
    rows = [{"build": "pages"}, None, {"build": "../x"}, {"src_hash": "h"}, {"build": BUILD}]
    history = parsed_builds(json.dumps({"seq": 2, "builds": rows}).encode())
    assert history is not None
    assert [entry["build"] for entry in history["builds"]] == ["pages", BUILD]


def test_a_hold_by_a_name_that_no_file_can_hold_stops_no_build(doc):
    """A build asks for the held folders and writes the file anew when a share has ended."""
    now = datetime.now().astimezone()
    ends = {"": (now + timedelta(days=1)).isoformat(), "a" * 16: (now - timedelta(days=1)).isoformat()}
    (doc.dir / "holds.json").write_text(
        json.dumps({BUILD: {"until": ends[""], "at": HALF, "by": HALF, "holders": ends}}), encoding="utf-8"
    )
    with hold_store.retention(doc, now) as held:
        assert held == {BUILD}


@pytest.mark.parametrize("wrong", ["/etc/hostname", "../main.tex", "a//b.tex", "", "a\0.tex", HALF, 7], ids=short)
def test_a_recipe_that_names_no_file_of_the_manuscript_says_nothing_of_what_was_read(doc, wrong):
    """A build and every summary look at the files a recipe names: a name that is none of theirs is looked at by neither,
    and the pages are judged by their times."""
    pages = doc.dir / BUILD
    (pages / "main.fls").write_text("INPUT main.tex\n", encoding="utf-8")
    good = warm.recipe(150, doc.main_rel, [], warm.Reads(frozenset({"main.tex"}), frozenset()), "d", [], "c")
    (pages / warm.RECIPE_NAME).write_text(json.dumps(good), encoding="utf-8")
    assert page_validity.outdated(doc, pages) is True
    (pages / warm.RECIPE_NAME).write_text(json.dumps({**good, "inside": ["main.tex", wrong]}), encoding="utf-8")
    assert page_validity.outdated(doc, pages) is None


@pytest.mark.parametrize("field", ["outside", "styles"])
@pytest.mark.parametrize("wrong", ["texmf/article.cls", "/t/a\0.sty", "/t/" + HALF, None], ids=short)
def test_a_recipe_with_a_path_that_no_file_has_is_not_followed(doc, field, wrong):
    """Neither the files a build read elsewhere nor its style files are asked for by a name that cannot be one."""
    pages = doc.dir / BUILD
    (pages / "main.fls").write_text("INPUT main.tex\n", encoding="utf-8")
    good = warm.recipe(150, doc.main_rel, [], warm.Reads(frozenset({"main.tex"}), frozenset()), "d", [], "c")
    (pages / warm.RECIPE_NAME).write_text(json.dumps({**good, field: [wrong]}), encoding="utf-8")
    assert page_validity.outdated(doc, pages) is None


@pytest.mark.parametrize("side", [HUGE, 0, -1, 2**31, 7.5, True, "9"], ids=short)
def test_a_slimmed_page_of_a_size_no_picture_has_is_left_out(doc, side):
    """A pick on a held build asks for the sizes its slimmed folder recorded."""
    rows = [{"name": "page-1.png", "w": 150, "h": 300}, {"name": "page-2.png", "w": 150, "h": side}]
    (doc.dir / BUILD / "slim.json").write_text(json.dumps({"pages": rows}), encoding="utf-8")
    assert page_folder_store.page_sizes(doc.dir / BUILD, 150) == [{"name": "page-1.png", "pt_w": 72.0, "pt_h": 144.0}]
