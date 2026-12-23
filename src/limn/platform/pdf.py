"""Poppler's page geometry report for the exact PDF that is rendered or queried."""

import subprocess
from pathlib import Path

from limn.platform.tool_route import run_tool


def page_report(pdf: Path, timeout: float) -> subprocess.CompletedProcess[bytes]:
    """Request all numbered MediaBoxes and rotations; pdfinfo clamps the last page to the actual count."""
    return run_tool(["pdfinfo", "-f", "1", "-l", "2147483647", "-box", str(pdf)], timeout)
