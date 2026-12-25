"""An instance config means the same to every reader: the shell's instances.sh, which starts the server, and the Python commands,
which must find the same state folder and port."""

import subprocess
import tempfile
from pathlib import Path

from hypothesis import example, given, settings, strategies as st

from limn.administration import migrate
from limn.administration.instance_config_store import env_get

INSTANCES_SH = Path(__file__).resolve().parents[1] / "instances.sh"
# What a config is put together from: parts of lines, and characters that only some readers take for a space or a line end.
PIECES = ["STATE_DIR=", "OTHER=", "/a", "b", "#", "'", '"', " ", "\t", "\v", "\f", "\r", "\n", "\r\n"]
PIECES += ["\u00a0", "\u3000", "\u2028", "\u0085", "\x1c"]
CONFIGS = st.lists(st.sampled_from(PIECES), max_size=8).map(lambda parts: "STATE_DIR=" + "".join(parts))


def readings(text: str) -> tuple[str, str | None]:
    """STATE_DIR of a config with this text, as env_get of instances.sh reads it (empty for an absent key) and as env_get of
    Python does. The shell's locale is one in which some awks take more characters for spaces."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "x.env"
        file.write_bytes(text.encode("utf-8"))
        script = 'eval "$(sed -n "/^env_get()/,/^}/p" "$1")"; env_get "$2" STATE_DIR'
        run = subprocess.run(
            ["bash", "-c", script, "x", str(INSTANCES_SH), str(file)],
            capture_output=True,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "en_US.UTF-8"},
            timeout=30,
            check=True,
        )
        return run.stdout.decode("utf-8").removesuffix("\n"), env_get(file, "STATE_DIR")


@settings(deadline=None)
@given(CONFIGS)
@example("STATE_DIR=/a\u00a0")
@example("STATE_DIR=/a\rSTATE_DIR=/b")
def test_a_config_value_is_the_same_in_the_shell_and_in_python(text: str):
    """The Python commands read the value the server was started with, whatever white space the file holds: a state folder that
    ends in a no-break space is not another folder, and a lone CR does not start a line."""
    shell, python = readings(text)
    assert (python or "") == shell


@settings(deadline=None)
@given(CONFIGS)
@example("STATE_DIR=/a\u00a0")
@example("STATE_DIR= /a")
def test_migrate_reads_the_value_that_the_shell_reads(text: str):
    """limn migrate takes a value from an old config as the server of that config did, so the copy names the same folder."""
    shell, _ = readings(text)
    assert migrate.parse(text).get("STATE_DIR", "") == shell
