"""Programs that stand in docker's place in tests that need no container."""

from pathlib import Path


def refusing_docker(folder: Path) -> Path:
    """A docker command in folder whose daemon runs and turns this account away, as on Linux before the account joins
    the docker group."""
    program = folder / "docker"
    program.write_text(
        "#!/bin/sh\necho 'permission denied while trying to connect to the Docker daemon socket at"
        " unix:///var/run/docker.sock' >&2\nexit 1\n"
    )
    program.chmod(0o755)
    return program
