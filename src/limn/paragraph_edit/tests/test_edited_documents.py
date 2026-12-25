"""Documents changed by `limn para` as the programs that people open them with read them: rhwp for HWP, LibreOffice for
Word. The files come from rhwp and from the test helper, so neither reader is Limn's own.

Run: LIMN_TEST_OFFICE_IMAGE=<image> uv run pytest -q src/limn/paragraph_edit/tests/test_edited_documents.py
"""

import json

import pytest

from limn.paragraph_edit.document_edit_service import edited
from limn.paragraph_edit.edit_values import DeleteParagraph, InsertParagraph, SetWording
from limn.platform.paragraphs import read_paragraphs

from helpers_office import Footnote, Para, Table, docx, hwpx
from helpers_office_image import docker_reached as docker_reached, in_image, needs_docker

OUTLINE = [
    "첫 문단이다.",
    Para(("보통 글과 ", "큰 글씨"), (Table([[["왼쪽 칸"], ["오른쪽 칸", "둘째 글"]]]),)),
    Para(("각주가 달린 글",), (Footnote(["각주 글"]),)),
    "지울 문단이다.",
    "마지막 문단이다.",
]
CHANGES = [
    SetWording(1, "첫 문단이다.", "첫 문단을 고쳤다."),
    SetWording(2, "보통 글과 큰 글씨", "보통 글과 아주 큰 글씨"),
    SetWording(5, "둘째 글", "고친 칸의 글"),
    InsertParagraph(5, "칸에 더한 글"),
    DeleteParagraph(3, "왼쪽 칸"),  # the only one of its cell: refused
]
SAID = ["첫 문단을 고쳤다.", "보통 글과 아주 큰 글씨", "왼쪽 칸", "오른쪽 칸", "고친 칸의 글", "칸에 더한 글"]


def change_all(name, raw):
    """The file after CHANGES, a new footnote text, a deletion and a paragraph at the very end."""
    refused = 0
    for change in CHANGES:
        made = edited(name, raw, change)
        if isinstance(made, tuple):
            raw = made[0]
        else:
            refused += 1
    assert refused == 1
    for now, change in (
        ("각주 글", lambda n: SetWording(n, "각주 글", "고친 각주")),
        ("지울 문단이다.", lambda n: DeleteParagraph(n, "지울 문단이다.")),
        ("마지막 문단이다.", lambda n: InsertParagraph(n, "맨 끝에 더한 문단이다.")),
    ):
        number = [p.text for p in read_paragraphs(name, raw)].index(now) + 1
        made = edited(name, raw, change(number))
        assert isinstance(made, tuple), made
        raw = made[0]
    return raw


REST = ["각주가 달린 글", "고친 각주", "마지막 문단이다.", "맨 끝에 더한 문단이다."]


@needs_docker
@pytest.mark.parametrize("suffix", ["hwp", "hwpx"])
def test_rhwp_opens_a_changed_hwp_document_and_prints_what_was_asked_for(docker_reached, tmp_path, suffix):
    """Every new text is on the page, the deleted one is not, and rhwp can write the file again without a loss."""
    (tmp_path / "a.hwpx").write_bytes(hwpx(OUTLINE))
    in_image(tmp_path, "rhwp", "convert", "a.hwpx", "a.hwp")
    file = tmp_path / ("a." + suffix)
    file.write_bytes(change_all(file.name, file.read_bytes()))
    in_image(tmp_path, "rhwp", "export-pdf", file.name, "-o", "a.pdf")
    in_image(tmp_path, "pdftotext", "-layout", "a.pdf", "a.txt")
    page = "".join((tmp_path / "a.txt").read_text(encoding="utf-8").split())
    for text in (*SAID, *REST):
        assert page.count("".join(text.split())) == 1, text
    assert "지울문단" not in page
    in_image(tmp_path, "rhwp", "convert", file.name, "again.hwp", "--verify")
    shapes = json.loads(in_image(tmp_path, "rhwp", "export-text", "again.hwp", "--json"))
    assert "첫 문단을 고쳤다." in shapes["pages"][0]["text"]


@needs_docker
def test_libreoffice_opens_a_changed_word_document_and_prints_what_was_asked_for(docker_reached, tmp_path):
    """The same changes in Word's format."""
    (tmp_path / "a.docx").write_bytes(change_all("a.docx", docx(*OUTLINE)))
    in_image(tmp_path, "soffice", "-env:UserInstallation=file:///tmp/o", "--headless", "--convert-to", "pdf", "a.docx")
    in_image(tmp_path, "pdftotext", "-layout", "a.pdf", "a.txt")
    page = "".join((tmp_path / "a.txt").read_text(encoding="utf-8").split())
    for text in (*SAID, *REST):
        assert "".join(text.split()) in page, text
    assert "지울문단" not in page
