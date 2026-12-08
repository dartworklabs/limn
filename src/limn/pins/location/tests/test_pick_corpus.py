"""Build small real manuscripts and require defensible pick answers for printed text."""

import json
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET

import pytest

from limn.administration.serve_documents import RunDocuments, pick_documents
from limn.builds import artifacts
from limn.builds.artifacts import BuildOk

from helpers import Base, needs_tex, needs_tex_files, pick, ps, set_config


@pytest.fixture
def pick_manuscript(request):
    """Give each case its own application, manuscript copy and build state."""
    manuscript = Base()
    manuscript.setUp()
    request.addfinalizer(manuscript.tearDown)
    return manuscript


def printed_token(word):
    """Match extracted words across case, ligature encoding and edge punctuation."""
    return re.sub(r"^\W+|\W+$", "", unicodedata.normalize("NFKC", word).casefold())


def pdf_pages(pdf):
    """Read published PDF word boxes using Poppler, independently of the pick implementation."""
    xml = subprocess.check_output(["pdftotext", "-bbox", str(pdf), "-"], timeout=30)
    return ET.fromstring(xml).findall(".//{*}page")


def find_drag(pages, phrase, occurrence):
    """Give the PDF-point drag around a phrase, counting repeats in page order."""
    needle = [printed_token(word) for word in phrase.split()]
    assert all(needle), phrase
    width = len(needle)
    for number, page in enumerate(pages, 1):
        words = page.findall("{*}word")
        tokens = [printed_token(word.text or "") for word in words]
        for start in range(len(tokens) - width + 1):
            if tokens[start : start + width] != needle:
                continue
            occurrence -= 1
            if occurrence == 0:
                hit = words[start : start + width]
                return {
                    "page": number,
                    "x0": min(float(word.attrib["xMin"]) for word in hit) - 0.5,
                    "y0": min(float(word.attrib["yMin"]) for word in hit) - 0.5,
                    "x1": max(float(word.attrib["xMax"]) for word in hit) + 0.5,
                    "y1": max(float(word.attrib["yMax"]) for word in hit) + 0.5,
                }
    pytest.fail(f"Missing printed phrase {phrase!r} or requested occurrence")


def check_pick(root, spec, answer):
    """Require the source line, or an explicit uncertainty outcome allowed for this selection."""
    assert spec["oracle"] in {"exact", "honest"}, spec
    assert spec["range"] in {"raw", "default"}, spec
    lo, hi = ("raw_lo", "raw_hi") if spec["range"] == "raw" else ("lo", "hi")
    wanted_file = str(root / spec["file"])
    line = spec["line"]
    weak = "원문 대조가 약합니다(" in answer.get("warn", "")
    if "error" in answer:
        reasons = {"no_source_here", *spec.get("refusals", [])}
        assert spec["oracle"] == "honest" and answer.get("reason") in reasons, (spec, answer)
        return
    assert {"file", lo, hi, "warn"} <= answer.keys(), answer
    correct = answer["file"] == wanted_file and answer[lo] <= line <= answer[hi]
    if spec["oracle"] == "honest":
        assert correct or weak, (spec, answer)
        return
    assert correct and not weak, (spec, answer)
    if "default_within" in spec:
        first, last = spec["default_within"]
        assert first <= answer["lo"] <= answer["hi"] <= last, (spec, answer)


def check_build(root, checks, previous=None):
    """Build through Limn, then ask its pick endpoint about the new publication's word boxes."""
    doc = ps.APP.docs[0]
    built = ps.APP.build_requests.build_all(doc)
    assert isinstance(built, BuildOk), built
    assert built.build != previous, built
    print(f"Build {built.elapsed_s:.2f}s")
    pdf_dir = artifacts.cur_pages(doc)
    assert pdf_dir.name == built.build
    pages = pdf_pages(pdf_dir / doc.pdf_name)
    for spec in checks:
        drag = find_drag(pages, spec["phrase"], spec.get("occurrence", 1))
        check_pick(root, spec, pick({**drag, "pdf_build": built.build}))
    return built.build


def apply_edits(root, edits):
    """Apply recorded literal substitutions and file renames before the next build."""
    for edit in edits:
        path = root / edit["file"]
        if "rename" in edit:
            destination = root / edit["rename"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            path.rename(destination)
        else:
            old, new = edit["replace"]
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, edit
            path.write_text(text.replace(old, new), encoding="utf-8")


def run_case(manuscript, case_file, data):
    """Build the declared manuscript once, with an extra publication for edit cases."""
    needs_tex_files(manuscript, *data["tex_files"])
    manuscript.main.unlink()
    shutil.copytree(case_file.parent / "ms", manuscript.src, symlinks=True, dirs_exist_ok=True)
    selected = pick_documents(manuscript.src, [], data.get("main"))
    assert isinstance(selected, RunDocuments), selected
    set_config(main=selected.main)
    assert data["picks"], case_file
    built = check_build(manuscript.src, data["picks"])
    if "rebuild" in data:
        rebuild = data["rebuild"]
        assert rebuild["edits"] and rebuild["picks"], rebuild
        apply_edits(manuscript.src, rebuild["edits"])
        check_build(manuscript.src, rebuild["picks"], previous=built)


def pytest_generate_tests(metafunc):
    """Collect manuscripts as separate cases so both CI workers can share the builds."""
    if "case_file" in metafunc.fixturenames:
        data = metafunc.config.rootpath / "tests" / "data" / "pick-corpus"
        files = sorted(data.glob("*/case.json"))
        assert files, f"No manuscripts found under {data}"
        metafunc.parametrize("case_file", files, ids=[file.parent.name for file in files])


@pytest.mark.tex
def test_real_tex_pick(pick_manuscript, case_file):
    """Check each manuscript's declared picks against its published PDF."""
    data = json.loads(case_file.read_text(encoding="utf-8"))
    tools = data.get("tools", [])
    needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex", *tools)(run_case)(
        pick_manuscript, case_file, data
    )
