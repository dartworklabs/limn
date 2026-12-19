"""A main push may reuse only the successful run that tested this exact integration tree."""

import importlib.util
from http.client import IncompleteRead
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("ci_reuse", ROOT / "tools" / "ci_reuse.py")
assert SPEC and SPEC.loader
reuse = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reuse)
BASE, HEAD, TREE = ("a" * 40, "b" * 40, "c" * 40)
REPO = "example/limn"


def decision(*, parents=(BASE, HEAD), tree=TREE, before=BASE, jobs=None, total=None, **change):
    """Supply the two public API responses without live network calls."""
    run = dict(
        id=12,
        path=".github/workflows/ci.yml",
        event="pull_request",
        status="completed",
        conclusion="success",
        head_sha=HEAD,
        head_repository={"full_name": REPO},
    )
    run.update(change)
    if jobs is None:
        jobs = [
            {"name": "lint", "conclusion": "success"},
            {"name": f"Verified {TREE} on {BASE}", "conclusion": "success"},
        ]

    def read(path):
        if path.startswith("actions/workflows/ci.yml/runs?"):
            assert "head_sha=" + HEAD in path
            return {"workflow_runs": [run]}
        assert path == "actions/runs/12/jobs?per_page=100"
        return {"jobs": jobs, "total_count": len(jobs) if total is None else total}

    return reuse.verified_run(REPO, before, tree, parents, read)


def test_reuse_only_for_the_exact_tree_and_both_parents():
    """The PR head alone cannot establish what the integration tests ran against."""
    assert decision() == 12
    assert decision(tree="d" * 40) is None
    assert decision(before="d" * 40) is None
    assert decision(parents=(BASE,)) is None
    assert decision(parents=(BASE, HEAD, TREE)) is None
    assert decision(parents=(TREE, HEAD), before=TREE) is None


@pytest.mark.parametrize(
    "change",
    [
        {"head_repository": {"full_name": "fork/limn"}},
        {"head_sha": BASE},
        {"event": "push"},
        {"path": ".github/workflows/other.yml"},
        {"status": "in_progress"},
        {"conclusion": "failure"},
        {"jobs": []},
        {"total": 101},
        {"jobs": [{"name": "lint", "conclusion": "success"}]},
        {
            "jobs": [
                {"name": f"Verified {TREE} on {BASE}", "conclusion": "success"},
                {"name": "test", "conclusion": "skipped"},
            ]
        },
    ],
)
def test_missing_or_untrusted_evidence_runs_every_job(change):
    """A skipped job, another workflow or an incomplete run must never authorize reuse."""
    assert decision(**change) is None


def test_unavailable_or_incomplete_api_runs_every_job():
    """Rate limits, invalid JSON and paginated results fall back to the full test matrix."""

    def offline(path):
        raise OSError("offline")

    def interrupted(path):
        raise IncompleteRead(b'{"workflow_runs":')

    for read in (offline, interrupted, lambda path: {}, lambda path: {"workflow_runs": [None]}):
        assert reuse.verified_run(REPO, BASE, TREE, (BASE, HEAD), read) is None
