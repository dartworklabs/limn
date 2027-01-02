"""A server started under a locale whose encoding is not UTF-8, as on an old Korean login."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3]
# Not a letter of EUC-KR, so a program that prints in the locale's encoding ends here.
LABEL = "메모 ✓ é"


@pytest.fixture(scope="module")
def euc_kr(tmp_path_factory) -> dict[str, str]:
    """The environment of a login in ko_KR.EUC-KR, its locale made here; skipped where it cannot be made."""
    if shutil.which("localedef") is None:
        pytest.skip("needs localedef")
    folder = tmp_path_factory.mktemp("locales")
    command = ["localedef", "-c", "-i", "ko_KR", "-f", "EUC-KR", str(folder / "ko_KR.EUC-KR")]
    subprocess.run(command, capture_output=True, timeout=60, check=False)
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("LC_", "LIMN_", "XDG_", "PYTHON"))}
    made = kept | {"LOCPATH": str(folder), "LANG": "ko_KR.EUC-KR", "PYTHONPATH": str(SRC)}
    ask = "import locale; print(locale.getpreferredencoding(False))"
    said = subprocess.run(
        [sys.executable, "-X", "utf8=0", "-c", ask], env=made, capture_output=True, text=True, check=False
    )
    if said.stdout.strip().lower() != "euc-kr":
        pytest.skip("localedef makes no EUC-KR locale here")
    return made


@pytest.mark.parametrize(
    "program", [["-m", "limn", "serve"], [str(SRC / "limn" / "server.py")]], ids=["limn serve", "unit"]
)
def test_a_server_starts_and_names_its_documents_when_the_locale_is_euc_kr(tmp_path, euc_kr, program):
    """`limn serve` and the server as a unit starts it: a file and a label outside the locale's letters are served as they
    are named, and the log is in UTF-8."""
    source = tmp_path / "원고"
    source.mkdir()
    (source / "메모é.md").write_text("# 메모\n\n본문 ✓\n", encoding="utf-8")
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    options = ["--manuscript", str(source), "--doc", f"memo={LABEL}:메모é.md", "--state-dir", str(tmp_path / "state")]
    command = [sys.executable, *program, *options, "--auth", "local", "--port", str(port)]
    log = tmp_path / "log"
    with log.open("wb") as out:
        server = subprocess.Popen(command, env=euc_kr | {"HOME": str(tmp_path)}, stdout=out, stderr=out)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=10) as answer:
                    said = json.loads(answer.read())
                break
            except OSError:
                assert server.poll() is None, log.read_text(encoding="utf-8", errors="replace")
                assert time.monotonic() < deadline
                time.sleep(0.05)
    finally:
        server.kill()
        server.wait(10)
    assert LABEL in json.dumps(said, ensure_ascii=False)
    assert "메모é.md" in json.dumps(said, ensure_ascii=False)
    assert "UnicodeEncodeError" not in log.read_text(encoding="utf-8")


def test_a_persons_own_choice_of_the_mode_stands(euc_kr):
    """PYTHONUTF8=0 keeps the locale's encoding: the program is not started anew against what the person set."""
    ask = "from limn.platform.utf8_mode import enter_utf8_mode as e; import sys; e(); print(sys.flags.utf8_mode)"
    for chosen, mode in (({"PYTHONUTF8": "0"}, "0"), ({}, "1")):
        said = subprocess.run(
            [sys.executable, "-c", ask], env=euc_kr | chosen, capture_output=True, text=True, check=False
        )
        assert said.stdout.strip() == mode, said.stderr
