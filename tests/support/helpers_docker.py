"""Programs that stand in docker's place in tests that need no container."""

import json
import sys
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


def fake_docker(folder: Path, image: str | None, log: Path, status: int = 0, known: str = "") -> Path:
    """A program in docker's place: it answers `version`, knows the images whose name holds `known` by the id given
    (None: not yet made), writes down every other call and ends a `run` with `status` - one that keeps a container open,
    whose first process is `cat`, when its input ends. `build` makes the image known. The file `images` beside it lists
    the images `image ls` finds."""
    program = folder / "docker"
    program.write_text(
        "#!%s\nimport json, os, sys\n"
        "args, image, made = sys.argv[1:], %r, %r\n"
        "if args[0] == 'version': print('29')\n"
        "elif args[:2] == ['image', 'inspect']:\n"
        "    if %r not in args[-1] or image is None and not os.path.exists(made): sys.exit(1)\n"
        "    print(image or 'sha256:made')\n"
        "elif args[0] == 'info': print('[]')\n"
        "elif args[:2] == ['image', 'ls']:\n"
        "    if os.path.exists(%r): print(open(%r).read())\n"
        "else:\n"
        "    open(%r, 'a').write(json.dumps(args) + '\\n')\n"
        "    if args[0] == 'build' or 'cat' in args: open(made, 'a').write(sys.stdin.read())\n"
        "    sys.exit(%d if args[0] == 'run' else 0)\n"
        % (sys.executable, image, str(folder / "made"), known, *[str(folder / "images")] * 2, str(log), status)
    )
    program.chmod(0o755)
    return program


def calls(log: Path) -> list[list[str]]:
    """The calls a fake docker wrote down."""
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
