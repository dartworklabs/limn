"""A release is started in a folder of its own before it replaces the installed one."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from limn.administration import update_trial_service as trial

SERVER = """
import http.server, sys, time
if sys.argv[1] == "version":
    {version}
    print("limn 9.9.9"); sys.exit()
{serve}
port = int(sys.argv[sys.argv.index("--port") + 1])
class Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = {body!r}
        self.send_response({status}); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
http.server.HTTPServer(("127.0.0.1", port), Answer).serve_forever()
"""


def release(folder: Path, *, version="", serve="", status=200, body=b'{"name": "limn", "version": "9.9.9"}') -> Path:
    """A stand-in for a release's command, broken in the given place."""
    command = folder / "limn"
    code = SERVER.format(version=version or "pass", serve=serve, status=status, body=body)
    command.write_text("#!%s\n%s" % (sys.executable, code), encoding="utf-8")
    command.chmod(0o755)
    return command


def test_a_release_that_serves_has_no_fault(tmp_path):
    """The ordinary release goes on to be installed."""
    assert trial.release_fault(release(tmp_path), tmp_path, seconds=20) is None


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        ({"version": "sys.exit(1)"}, "limn command does not run"),
        ({"serve": 'sys.exit("no module of that name")'}, "no module of that name"),
        ({"serve": "time.sleep(60)"}, "does not answer"),
        ({"status": 500}, "HTTP 500"),
        ({"body": b'{"name": "limn", "version": "1.0.0"}'}, "another version"),
    ],
)
def test_a_release_that_cannot_serve_is_told_with_its_cause(tmp_path, broken, said):
    """Each of these once took every running server down, one after the other."""
    fault = trial.release_fault(release(tmp_path, **broken), tmp_path, seconds=3)
    assert fault is not None and said in fault


def test_the_trial_sees_nothing_of_this_account(tmp_path, monkeypatch):
    """A new server refreshes the agent skill in its home folder and tells systemd that it is up: not for a trial."""
    seen = tmp_path / "seen"
    monkeypatch.setenv("NOTIFY_SOCKET", "/run/user/1/notify")
    monkeypatch.setenv("LIMN_CONFIG_DIR", "/etc/limn")
    monkeypatch.setenv("XDG_STATE_HOME", "/var/lib/alice")
    serve = "import os; open(%r, 'w').write(repr(dict(os.environ)))" % str(seen)
    assert trial.release_fault(release(tmp_path, serve=serve), tmp_path, seconds=20) is None
    env = seen.read_text(encoding="utf-8")
    assert os.environ["HOME"] not in env.split("'HOME': ")[1].split(",")[0]
    assert "NOTIFY_SOCKET" not in env and "LIMN_CONFIG_DIR" not in env and "XDG_STATE_HOME" not in env


@pytest.mark.parametrize(("serve", "status"), [("", 0), ("sys.exit(1)", trial.FAULTY)])
def test_the_command_installs_apart_and_gives_the_verdict(tmp_path, monkeypatch, capsys, serve, status):
    """uv is asked for an environment in the cache folder only, never for its tool folder."""
    made = release(tmp_path, serve=serve)
    log = tmp_path / "log"
    uv = tmp_path / "uv"
    uv.write_text(
        '#!/bin/sh\necho "$*" >> %s\ncase "$1" in venv) for d; do :; done; mkdir -p "$d/bin";; '
        'pip) cp %s "$(dirname "$4")/limn";; esac\n' % (log, made),
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert trial.main([str(uv), "git+https://example.invalid/limn@v9.9.9"]) == status
    calls = log.read_text(encoding="utf-8")
    assert "tool" not in calls and calls.count(str(tmp_path / "cache" / "limn")) == 2
    assert not list((tmp_path / "cache" / "limn").iterdir())
    assert ("ends at once" in capsys.readouterr().err) == bool(status)


def test_what_cannot_be_tried_is_left_to_the_installation(tmp_path, monkeypatch):
    """No network or no room is told by the installation itself, in uv's own words."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert trial.main([str(tmp_path / "no-uv"), "spec"]) == trial.UNTRIED
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "file"))
    assert trial.main(["/bin/true", "spec"]) == trial.UNTRIED


def test_no_server_of_a_trial_is_left(tmp_path):
    """The trial's server ends with the trial, also one that does not end by itself when it is asked to."""
    serve = "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN)"
    command = release(tmp_path, serve=serve)
    assert trial.release_fault(command, tmp_path, seconds=20) is None
    left = subprocess.run(["pgrep", "-f", str(command)], capture_output=True, text=True, check=False)
    assert left.stdout == ""


@pytest.mark.parametrize("gone", [signal.SIGHUP, signal.SIGTERM])
def test_a_trial_that_is_ended_leaves_no_server_and_no_files(tmp_path, gone):
    """A terminal that is closed ends the command. The trial's server has a session of its own and would go on."""
    started = tmp_path / "started"
    made = release(tmp_path, serve="import os; open(%r, 'w').write(str(os.getpid())); time.sleep(60)" % str(started))
    uv = tmp_path / "uv"
    uv.write_text(
        '#!/bin/sh\ncase "$1" in venv) for d; do :; done; mkdir -p "$d/bin";; pip) cp %s "$(dirname "$4")/limn";; esac\n'
        % made,
        encoding="utf-8",
    )
    uv.chmod(0o755)
    code = "import sys; from limn.administration.update_trial_service import main; sys.exit(main(sys.argv[1:]))"
    env = {**os.environ, "XDG_CACHE_HOME": str(tmp_path / "cache")}
    trying = subprocess.Popen([sys.executable, "-c", code, str(uv), "source"], env=env)
    deadline = time.monotonic() + 20
    while not (started.exists() and started.read_text()) and time.monotonic() < deadline:
        time.sleep(0.02)
    trying.send_signal(gone)
    assert trying.wait(20) not in (0, trial.FAULTY, trial.UNTRIED)
    with pytest.raises(ProcessLookupError):
        os.kill(int(started.read_text()), 0)
    assert not list((tmp_path / "cache/limn").iterdir())
