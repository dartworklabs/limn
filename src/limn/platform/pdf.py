"""Poppler's page geometry report for the exact PDF that is rendered or queried."""

import subprocess
from pathlib import Path


def page_report(pdf: Path, timeout: float) -> subprocess.CompletedProcess[bytes]:
    """Request all numbered MediaBoxes and rotations; pdfinfo clamps the last page to the actual count."""
    return subprocess.run(
        ["pdfinfo", "-f", "1", "-l", "2147483647", "-box", str(pdf)],
        capture_output=True,
        timeout=timeout,
        check=False,
    )
