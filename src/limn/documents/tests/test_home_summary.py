"""What a paper of several documents shows in its home's list (limn.documents.home_service)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.documents.home_service import HomeSummary


def document(key: str, *pages: str, drawn: bool = False) -> SimpleNamespace:
    """A document with these page files in its build on screen; drawn by the browser from its source when drawn."""
    meta: dict[str, object] = {
        "pages": [{"name": name} for name in pages],
        "pages_build": "b 1" if pages else None,
        "built_at": "2027-01-01 09:00:00",
        "head": "?",
        "build": None,
        "last_build": None,
    }
    return SimpleNamespace(
        key=key, renders_in_browser=drawn, made=SimpleNamespace(brief={"building": False}, meta=meta)
    )


@pytest.mark.parametrize(
    ("documents", "cover", "opens"),
    [
        ([document("main", "p1.png", "p2.png"), document("extra", "q1.png")], "pages/b%201/p1.png", True),
        ([document("main"), document("부록 1", "q1.png")], "pages/b%201/q1.png?doc=%EB%B6%80%EB%A1%9D%201", True),
        ([document("notes", drawn=True)], None, True),
        ([document("main"), document("notes", drawn=True)], None, True),
        ([document("main")], None, False),
    ],
)
def test_a_paper_opens_when_any_of_its_documents_can_be_read(
    documents: list[SimpleNamespace], cover: str | None, opens: bool
) -> None:
    """The cover is the first page there is, whichever document it is of; one without pages needs none to be read."""
    summary = HomeSummary(
        manuscript=Path("/nowhere"),
        state=Path("/nowhere"),
        dpi=150,
        docs=documents,
        builds=SimpleNamespace(summary=lambda doc, _state, _dpi: doc.made),
        sync_status=dict,
        pins=dict,
        from_commits=False,
    )()
    assert (summary["cover"], summary["opens"]) == (cover, opens)
