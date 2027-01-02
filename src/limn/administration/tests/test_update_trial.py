"""A release is started in a folder of its own before it replaces the installed one."""

import ast
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from limn.administration import update_trial_service as trial
from limn.administration.older_version_service import FIRST_SERVED

from helpers_time import longer_limits

SERVER = """
import http.server, socketserver, sys, time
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
# Not HTTPServer, which looks up the address's name before it listens: on macOS that can take longer than the trial.
socketserver.TCPServer(("127.0.0.1", port), Answer).serve_forever()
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


def fault_in_time(command: Path, folder: Path) -> str | None:
    """What the trial says of a release that is given as long as this machine needs to start it."""
    fault: str | None = None
    for seconds in longer_limits(3):
        fault = trial.release_fault(command, folder, seconds=seconds)
        if fault != "its limn command does not run" and "does not answer" not in str(fault):
            break  # those two are said of a sound release too, when the time was too short for it
    return fault


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        ({"serve": 'sys.exit("no module of that name")'}, "no module of that name"),
        ({"status": 500}, "HTTP 500"),
        ({"body": b'{"name": "limn", "version": "1.0.0"}'}, "another version"),
    ],
)
def test_a_release_that_cannot_serve_is_told_with_its_cause(tmp_path, broken, said):
    """Each of these once took every running server down, one after the other."""
    fault = fault_in_time(release(tmp_path, **broken), tmp_path)
    assert fault is not None and said in fault


def test_a_release_whose_command_fails_is_told_so(tmp_path):
    """Its command says no version: no server is started."""
    broken = release(tmp_path, version="sys.exit(1)")
    assert trial.release_fault(broken, tmp_path, seconds=30) == "its limn command does not run"


def test_a_release_that_never_answers_is_told_with_its_cause(tmp_path):
    """Its server runs and says nothing: the trial ends with its time. The time is for the version too, which comes first."""
    fault: str | None = "its limn command does not run"
    for seconds in longer_limits(2):
        if fault == "its limn command does not run":
            fault = trial.release_fault(release(tmp_path, serve="time.sleep(600)"), tmp_path, seconds=seconds)
    assert fault is not None and "does not answer" in fault


def test_the_trial_sees_nothing_of_this_account(tmp_path, monkeypatch):
    """A new server refreshes the agent skill in its home folder and tells systemd that it is up: not for a trial."""
    seen = tmp_path / "seen"
    monkeypatch.setenv("NOTIFY_SOCKET", "/run/user/1/notify")
    monkeypatch.setenv("LIMN_CONFIG_DIR", "/etc/limn")
    monkeypatch.setenv("XDG_STATE_HOME", "/var/lib/alice")
    monkeypatch.setenv("FORGE_TOKEN", "secret")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/1/agent")
    serve = "import os; open(%r, 'w').write(repr(dict(os.environ)))" % str(seen)
    assert trial.release_fault(release(tmp_path, serve=serve), tmp_path, seconds=20) is None
    env = ast.literal_eval(seen.read_text(encoding="utf-8"))
    own = {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "PYTHONDONTWRITEBYTECODE"}
    assert set(env) - {"__CF_USER_TEXT_ENCODING"} <= own  # macOS adds that one to every program
    assert all(Path(env[name]).is_relative_to(tmp_path) for name in ("HOME", "TMPDIR"))


def test_this_version_passes_on_a_machine_without_tex(tmp_path, monkeypatch):
    """The real server, with nothing on PATH but a Docker that has no image. A LaTeX trial would have refused every release
    to a person who reads Markdown or Word files, and made an image of 1.4 GB for one who builds with Docker."""
    programs = tmp_path / "bin"
    programs.mkdir()
    asked = tmp_path / "asked"
    (programs / "docker").write_text('#!/bin/sh\necho "$*" >> "%s"\nexit 1\n' % asked, encoding="utf-8")
    (programs / "docker").chmod(0o755)
    (programs / "sh").symlink_to("/bin/sh")
    command = tmp_path / "limn"
    source = Path(trial.__file__).parents[2]
    command.write_text(
        "#!%s\nimport sys; sys.path.insert(0, %r)\nfrom limn.cli import main\nsys.exit(main())\n"
        % (sys.executable, str(source)),
        encoding="utf-8",
    )
    command.chmod(0o755)
    monkeypatch.setenv("PATH", str(programs))
    assert trial.release_fault(command, tmp_path, seconds=30) is None
    assert not asked.exists() or "build" not in asked.read_text(encoding="utf-8")


def test_a_release_from_before_markdown_is_asked_for_its_version_alone(tmp_path):
    """Its server would build a LaTeX document first. The way back to it stays open."""
    old = 'print("limn 0.4.47"); sys.exit()'
    assert trial.release_fault(release(tmp_path, version=old, serve="sys.exit(1)"), tmp_path, seconds=30) is None
    assert FIRST_SERVED[".md"] == (0, 4, 48)
    known = 'print("limn 0.4.48"); sys.exit()'
    assert trial.release_fault(release(tmp_path, version=known, serve="sys.exit(1)"), tmp_path, seconds=30)


def test_a_folder_where_nothing_may_run_says_nothing_of_the_release(tmp_path, monkeypatch):
    """A cache folder on a file system without execution. The installed release has a folder elsewhere and runs."""
    uv = tmp_path / "uv"
    uv.write_text(
        '#!/bin/sh\ncase "$1" in venv) for d; do :; done; mkdir -p "$d/bin";; pip) : > "$(dirname "$4")/limn";; esac\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert trial.main([str(uv), "source"]) == trial.UNTRIED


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
