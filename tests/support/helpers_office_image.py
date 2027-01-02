"""The image LIMN_TEST_OFFICE_IMAGE names, for tests that need the real rhwp, LibreOffice or Poppler.

CI's office-container job makes Limn's own image and names it; without that variable these tests skip.
"""

import os
import subprocess
from pathlib import Path

import pytest

IMAGE = os.environ.get("LIMN_TEST_OFFICE_IMAGE", "")
needs_docker = pytest.mark.skipif(not IMAGE, reason="LIMN_TEST_OFFICE_IMAGE names no image")


@pytest.fixture(scope="module")
def docker_reached():
    """The machine's Docker, which the root conftest.py keeps from every other test."""
    with pytest.MonkeyPatch.context() as patch:
        if host := os.environ["LIMN_TEST_DOCKER_HOST"]:
            patch.setenv("DOCKER_HOST", host)
        else:
            patch.delenv("DOCKER_HOST")
        yield


def in_image(folder: Path, *command: str) -> str:
    """Run a command of the image on folder, which it sees as its working folder, and return what it prints."""
    user = "%d:%d" % (os.getuid(), os.getgid())
    run = ["docker", "run", "--rm", "--network", "none", "--user", user, "-v", "%s:/work" % folder, "-w", "/work"]
    done = subprocess.run([*run, "-e", "HOME=/tmp", IMAGE, *command], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout
