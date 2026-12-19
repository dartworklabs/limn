"""Check public Actions results before repeating the PR suite on a main merge."""

import json
import os
import subprocess
import urllib.request
from http.client import HTTPException
from pathlib import Path


def verified_run(repo, before, tree, parents, read):
    """Return a successful PR run ID only with a complete, matching check record."""
    if len(parents) != 2 or parents[0] != before:
        return None
    head = parents[1]
    try:
        runs = read(f"actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}&per_page=1")
        run = runs["workflow_runs"][0]
        if not (
            run["event"] == "pull_request"
            and run["head_repository"]["full_name"] == repo
            and run["head_sha"] == head
            and run["path"] == ".github/workflows/ci.yml"
            and run["status"] == "completed"
            and run["conclusion"] == "success"
            and type(run["id"]) is int
        ):
            return None
        result = read(f"actions/runs/{run['id']}/jobs?per_page=100")
        jobs = result["jobs"]
        if (
            len(jobs) == result["total_count"]
            and all(job["conclusion"] == "success" for job in jobs)
            and any(job["name"] == f"Verified {tree} on {before}" for job in jobs)
        ):
            return run["id"]
    except (OSError, HTTPException, ValueError, LookupError, TypeError) as error:
        print(f"Could not verify the earlier run ({type(error).__name__}). Running all jobs.")
    return None


def main():
    """PRs always run the suite. Public metadata needs no token or checkout credentials."""
    repo = os.environ["GITHUB_REPOSITORY"]

    def read(path):
        with urllib.request.urlopen(f"https://api.github.com/repos/{repo}/{path}", timeout=5) as response:
            return json.load(response)

    commit, tree, *parents = subprocess.check_output(
        ["git", "show", "-s", "--format=%H %T %P", "HEAD"], text=True
    ).split()
    if commit != os.environ["GITHUB_SHA"]:
        raise SystemExit("Checkout differs from the triggering commit")
    run = None
    if os.environ["GITHUB_EVENT_NAME"] == "push" and os.environ["GITHUB_REF"] == "refs/heads/main":
        run = verified_run(repo, os.environ["BEFORE"], tree, parents, read)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print(f"tree={tree}", file=output)
        print(f"reuse={'true' if run else 'false'}", file=output)
    if run:
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            print(
                f"Tree `{tree}` passed in [PR run {run}](https://github.com/{repo}/actions/runs/{run}).", file=summary
            )
    else:
        print(f"Running the full suite on {tree}.")


if __name__ == "__main__":
    main()
