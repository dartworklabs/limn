"""Type-check the production code as on Linux and as on macOS: no error is allowed on either.

basedpyright reads its settings from [tool.basedpyright] in pyproject.toml. It would also pass over every error that a
file of recorded ones (.basedpyright/baseline.json) holds. There is none, and one that is there fails the run, so an
error can only be repaired.

Run: uv run python tools/check_types.py
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Contributors type-check on macOS too, where the standard library declares fewer names (os.sched_getaffinity).
PLATFORMS = ("Linux", "Darwin")


def recorded_errors(root: Path) -> Path | None:
    """The file of errors basedpyright would pass over in the project at root, or None when there is none."""
    recorded = root / ".basedpyright" / "baseline.json"
    return recorded if recorded.exists() else None


def main() -> int:
    """Run basedpyright for each platform; exit 1 when a run fails or errors are recorded instead of repaired."""
    command = shutil.which("basedpyright")
    if command is None:
        print("basedpyright is not installed: run `uv sync --group dev` first", file=sys.stderr)
        return 1
    if recorded := recorded_errors(ROOT):
        print(f"{recorded.relative_to(ROOT)} hides type errors: repair them and delete it", file=sys.stderr)
        return 1
    failed = []
    for platform in PLATFORMS:
        print(f"basedpyright --pythonplatform {platform}", flush=True)
        if subprocess.run([command, "--pythonplatform", platform], cwd=ROOT, check=False).returncode != 0:
            failed.append(platform)
    if failed:
        print(f"type errors ({', '.join(failed)})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
