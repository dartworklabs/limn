"""limn.builds.tex_container_service - LaTeX tools in Docker containers.

The parts that need no Docker are tested directly: the commands written for PATH (run with a recording program in
docker's place), the script that ends a tool with its client, mounts, and what startup says without Docker. The `docker`
tests start real containers from the image LIMN_TEST_TEX_IMAGE names (CI's tex-container job makes Limn's own); without
that variable they skip.

Run: uv run pytest -q src/limn/builds/tests/test_tex_container.py
"""

import csv
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from limn.builds import tex_container_service as tex
from limn.platform import tool_route
from limn.runtime.startup import StartupRefused

from helpers_docker import refusing_docker
from helpers_process import process_gone

IMAGE = os.environ.get("LIMN_TEST_TEX_IMAGE", "")
needs_docker = pytest.mark.skipif(not IMAGE, reason="LIMN_TEST_TEX_IMAGE names no image")
needs_perl = pytest.mark.skipif(shutil.which("perl") is None, reason="perl not available")
RUNNER = tex.IMAGE_DIR / "run.pl"


def wait_for(condition, within=10.0):
    """Whether condition() came true within `within` seconds."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def private_env(monkeypatch, tmp_path):
    """A PATH and a cache folder of the test's own, put back afterwards."""
    monkeypatch.setenv("PATH", os.environ["PATH"])
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    return tmp_path


# ---------------------------------------------------------------- the commands on PATH


def recording_docker(folder: Path) -> Path:
    """A program that stands where docker does and prints its arguments and whether its stdin has ended."""
    program = folder / "my docker"
    program.write_text(
        "#!%s\nimport json, select, sys\n"
        "ended = bool(select.select([0], [], [], 0.2)[0])\n"
        "print(json.dumps([sys.argv[1:], ended]))\n" % sys.executable
    )
    program.chmod(0o755)
    return program


def test_a_command_hands_its_arguments_and_folder_to_the_container(private_env):
    """Arguments arrive untouched, the working folder goes along, and stdin stays open although the caller's is closed:
    an ended stdin would tell the container that the client is gone."""
    commands = tex.command_folder(private_env / "a state's folder")
    tex.write_command(commands, "latexmk", str(recording_docker(private_env)), "box", "sha256:1", in_folder=True)
    work = private_env / "my paper"
    work.mkdir()
    given = ["-e", "$x = 'a b';", "", "main $HOME.tex"]
    done = subprocess.run(
        [commands / "latexmk", *given], cwd=work, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True
    )
    argv, ended = json.loads(done.stdout)
    assert argv[argv.index("-w") + 1] == str(work)
    assert "max_print_line" in argv, "TeX in the container would break the lines of its log"
    assert argv[-len(given) - 4 :] == ["box", "perl", tex.RUNNER, "latexmk", *given]
    assert not ended


def test_a_command_file_changes_with_the_image_only(private_env):
    """The build recipe counts the file's stat (limn.builds.cold_recipe): a restart must keep it, a new image must
    not."""
    commands = tex.command_folder(private_env / "state")

    def written(image_id: str) -> os.stat_result:
        """The file's stat after a start with that image."""
        tex.write_command(commands, "latexmk", "/usr/bin/docker", "box", image_id, in_folder=True)
        return (commands / "latexmk").stat()

    first = written("sha256:1")
    again = written("sha256:1")
    other = written("sha256:2")
    assert (again.st_ino, again.st_mtime_ns) == (first.st_ino, first.st_mtime_ns)
    assert (other.st_ino, other.st_mtime_ns) != (first.st_ino, first.st_mtime_ns)


@pytest.mark.parametrize("name", ["plain", "with, comma", 'with "quote", too', "공백 있는 폴더"])
def test_a_mount_names_any_folder(name):
    """Docker reads --mount as one CSV record: a comma in a path must not become a second option."""
    fields = next(csv.reader([tex.Mount(Path("/s") / name, "/s/" + name).argument()]))
    assert fields == ["type=bind", "src=/s/" + name, "dst=/s/" + name, "readonly"]


def test_a_linked_folder_is_mounted_under_both_names(tmp_path):
    """latexmk starts in the real folder while SyncTeX is handed the name given on the command line."""
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    real = os.path.realpath(tmp_path / "real")
    assert [m.at for m in tex.folder_mounts(tmp_path / "link", True)] == [str(tmp_path / "link"), real]
    assert [m.at for m in tex.folder_mounts(Path(real), True)] == [real]


# ---------------------------------------------------------------- run.pl


@needs_perl
def test_the_runner_passes_output_and_status_through():
    """The caller sees the tool's own bytes, exit status and a missing tool's 127."""

    def run(*argv: str) -> subprocess.CompletedProcess[bytes]:
        """The runner with an open stdin, as the docker client gives it."""
        read, write = os.pipe()
        try:
            return subprocess.run(["perl", RUNNER, *argv], stdin=read, capture_output=True, timeout=20, check=False)
        finally:
            os.close(read)
            os.close(write)

    code = "import sys; sys.stdout.buffer.write(bytes(range(256)) * 999); sys.exit(7)"
    done = run(sys.executable, "-c", code)
    assert (done.returncode, done.stdout) == (7, bytes(range(256)) * 999)
    assert run("no-such-tool").returncode == 127
    assert run(sys.executable, "-c", "import os; os.kill(os.getpid(), 9)").returncode == 128 + signal.SIGKILL


@needs_perl
def test_the_runner_kills_the_tool_and_its_children_when_the_client_is_gone(tmp_path):
    """The end of stdin is the only sign a killed docker client leaves: pdflatex under latexmk must end as well."""
    code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open(%r, 'w').write('%%d\\n' %% child.pid)\ntime.sleep(60)\n" % str(tmp_path / "pid")
    )
    runner = subprocess.Popen(["perl", RUNNER, sys.executable, "-c", code], stdin=subprocess.PIPE)
    try:
        assert wait_for(lambda: (tmp_path / "pid").is_file() and (tmp_path / "pid").read_text().endswith("\n"))
        child = int((tmp_path / "pid").read_text())
        assert not process_gone(child)
        runner.stdin.close()
        assert runner.wait(10) == 128 + signal.SIGKILL
        assert wait_for(lambda: process_gone(child))
    finally:
        runner.kill()
        runner.wait()


# ---------------------------------------------------------------- startup without Docker


def test_a_machine_without_docker(private_env, monkeypatch, capsys):
    """auto serves on with a hint, docker refuses with a reason, and neither touches PATH."""
    monkeypatch.setenv("PATH", str(private_env))
    builds = [private_env / "state" / "build"]
    assert tex.start_tex("auto", None, private_env / "state", builds) is None
    assert "latexmk not found" in capsys.readouterr().out
    refused = tex.start_tex("docker", None, private_env / "state", builds)
    assert isinstance(refused, StartupRefused)
    assert "no Docker answers" in refused.message
    assert os.environ["PATH"] == str(private_env)


def test_an_account_that_may_not_use_docker_is_told_so(private_env, monkeypatch, capsys):
    """ "Start Docker" sends a person in circles whose Docker runs and only turns this account away."""
    refusing_docker(private_env)
    monkeypatch.setenv("PATH", "%s:/usr/bin:/bin" % private_env)
    monkeypatch.setattr(tex.shutil, "which", lambda tool: str(private_env / tool) if tool == "docker" else None)
    builds = [private_env / "state" / "build"]
    assert tex.start_tex("auto", None, private_env / "state", builds) is None
    warned = capsys.readouterr().out
    refused = tex.start_tex("docker", None, private_env / "state", builds)
    assert isinstance(refused, StartupRefused)
    for said in (warned, refused.message):
        assert "this account may not use it" in said and tex.ACCESS_PAGE in said
        assert "start Docker" not in said and "no Docker answers" not in said


def test_docker_is_not_asked_when_latexmk_is_installed(private_env, monkeypatch):
    """An ordinary start costs no docker process: the one on PATH here would leave a mark."""
    for name, body in (("latexmk", "exit 0"), ("docker", "touch '%s'" % (private_env / "asked"))):
        (private_env / name).write_text("#!/bin/sh\n%s\n" % body)
        (private_env / name).chmod(0o755)
    monkeypatch.setenv("PATH", "%s:/usr/bin:/bin" % private_env)
    assert tex.start_tex("auto", None, private_env / "state", [private_env / "state" / "build"]) is None
    assert not (private_env / "asked").exists()


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker not available")
def test_a_tex_without_the_synctex_command_is_named_at_the_start(private_env, monkeypatch, capsys):
    """Fedora has the command in a package of its own. Without it a drag finds its line and no place is marked on the
    page, so the start says what is missing - to a server of a LaTeX document, and only then."""
    tools = private_env / "tools"
    tools.mkdir()
    for name in ("latexmk", "synctex"):
        (tools / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    builds = [private_env / "state" / "build"]
    assert tex.start_tex("auto", None, private_env / "state", builds) is None
    assert capsys.readouterr().out == ""
    (tools / "synctex").unlink()
    assert tex.start_tex("auto", None, private_env / "state", []) is None
    assert capsys.readouterr().out == ""
    assert tex.start_tex("auto", None, private_env / "state", builds) is None
    assert capsys.readouterr().out.startswith("warning     synctex not found")


def test_a_server_of_another_test_reaches_no_docker(private_env):
    """CI's runners have Docker and no latexmk: without conftest.py's DOCKER_HOST, any test's server starts containers."""
    refused = tex.start_tex("docker", None, private_env / "state", [private_env / "state" / "build"])
    assert isinstance(refused, StartupRefused)
    assert "no Docker answers" in refused.message


def test_a_new_tex_image_names_the_older_ones(private_env, monkeypatch, capsys):
    """The same for the image that runs LaTeX (test_office_container.py has the rest); an image the owner named with
    --tex-image replaces none of Limn's."""
    bin_folder = private_env / "bin"
    bin_folder.mkdir()
    (bin_folder / "docker").write_text(
        "#!/bin/sh\ncase \"$1 $2\" in\n'image ls') echo limn-tex:0123456789ab ;;\n"
        "'image inspect') test -e '%(made)s' && echo sha256:1 ;;\n'build -t'|pull*) touch '%(made)s' ;;\nrun*|exec*) exit 1 ;;\nesac\n"
        % {"made": private_env / "made"}
    )
    (bin_folder / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", "%s:/usr/bin:/bin" % bin_folder)
    for image, told in ((None, True), ("mine", False)):
        (private_env / "made").unlink(missing_ok=True)
        assert isinstance(
            tex.start_tex("docker", image, private_env / "state", [private_env / "build"]), StartupRefused
        )
        assert ("docker image rm limn-tex:0123456789ab" in capsys.readouterr().out) is told


# ---------------------------------------------------------------- a container that ends while the server runs


def keeping_docker(folder: Path) -> Path:
    """A program in docker's place that holds each container open until its input ends or a file `stop` appears, which
    it takes away. `runs` gets a line for every container, and `exec` works once there is one. `down` makes it answer
    nothing. `hang` makes containers that run no command and end by a kill alone; one looks for it before `runs` tells of
    it, so a `hang` made after that is for the next one. While `slow` is there, `rm` makes `removing` and does not end;
    `replaced` makes it move the program away to `docker.old`."""
    program = folder / "docker"
    program.write_text(
        "#!%s\nimport os, select, sys, time\nfrom pathlib import Path\n"
        "here, args = Path(%r), sys.argv[1:]\n"
        "if (here / 'down').exists(): sys.exit(1)\n"
        "if args[0] == 'exec' and not (here / 'runs').exists(): sys.exit(1)\n"
        "if args[0] == 'exec' and (here / 'hang').exists(): sys.exit(1)\n"
        "if args[0] == 'rm' and (here / 'replaced').exists(): (here / 'docker').rename(here / 'docker.old')\n"
        "if args[0] == 'rm' and (here / 'slow').exists():\n"
        "    (here / 'removing').touch()\n"
        "    while (here / 'slow').exists(): time.sleep(0.01)\n"
        "if args[0] == 'run':\n"
        "    hangs = (here / 'hang').exists()\n"
        "    with open(here / 'runs', 'a') as runs: runs.write(args[args.index('--name') + 1] + '\\n')\n"
        "    if hangs: time.sleep(60)\n"
        "    while not (select.select([0], [], [], 0.02)[0] and not os.read(0, 1)):\n"
        "        if (here / 'stop').exists():\n"
        "            (here / 'stop').unlink()\n"
        "            break\n" % (sys.executable, str(folder))
    )
    program.chmod(0o755)
    return program


def test_a_container_that_ends_is_started_again_once_docker_answers(private_env, monkeypatch, capsys):
    """A Docker that restarts takes the containers away. The server goes on, so its tools have to come back by themselves:
    nobody reads "no such container" as "stop Limn and start it again"."""
    monkeypatch.setattr(tex, "AGAIN_S", 0.05)
    containers = tex.TexContainers(tex.Docker(str(keeping_docker(private_env))), private_env / "commands")
    runs = private_env / "runs"
    try:
        assert containers.start("one", "image", "1:1", []) is None
        containers.lead(["synctex"], "one")
        (private_env / "down").touch()
        (private_env / "stop").touch()
        assert wait_for(lambda: "Docker" in capsys.readouterr().out)
        time.sleep(0.3)
        assert runs.read_text() == "one\n"
        (private_env / "down").unlink()
        assert wait_for(lambda: runs.read_text() == "one\none\n")
        assert wait_for(lambda: "again" in capsys.readouterr().out)
    finally:
        containers.close()
    time.sleep(0.3)
    assert runs.read_text() == "one\none\n", "a server that ended starts no container"


def test_a_docker_program_that_is_replaced_meanwhile_is_asked_again(private_env, monkeypatch, capsys):
    """An update of Docker takes its program away for a moment, which may be between two orders. The container comes
    back all the same."""
    monkeypatch.setattr(tex, "AGAIN_S", 0.05)
    containers = tex.TexContainers(tex.Docker(str(keeping_docker(private_env))), private_env / "commands")
    try:
        assert containers.start("one", "image", "1:1", []) is None
        containers.lead(["synctex"], "one")
        (private_env / "replaced").touch()
        (private_env / "stop").touch()
        assert wait_for((private_env / "docker.old").exists)
        time.sleep(0.3)
        (private_env / "replaced").unlink()
        (private_env / "docker.old").rename(private_env / "docker")
        assert wait_for(lambda: "runs again" in capsys.readouterr().out)
        # The stand-in answers for any container once the first one ran, so the second may still be on its way.
        assert wait_for(lambda: (private_env / "runs").read_text() == "one\none\n")
    finally:
        containers.close()


def test_a_container_that_does_not_come_up_leaves_no_process_and_no_pipe(private_env, monkeypatch, capsys):
    """Docker may take the order and hang, again and again while the server runs for weeks: each attempt given up is
    ended before the next one, and what is replaced closes its pipes. An attempt is known by the process the server
    started: one given up this soon may end before its program has run a line."""
    for name, seconds in (("AGAIN_S", 0.05), ("STOP_S", 0.1)):
        monkeypatch.setattr(tex, name, seconds)
    monkeypatch.setattr(tex, "START_S", 20)
    containers = tex.TexContainers(tex.Docker(str(keeping_docker(private_env))), private_env / "commands")
    started = []

    def is_replaced() -> bool:
        """Whether another process stands for the container than the last one seen; it is the last one seen from now on."""
        if started and containers.running["one"] is started[-1]:
            return False
        started.append(containers.running["one"])
        return True

    try:
        assert containers.start("one", "image", "1:1", []) is None
        assert is_replaced()
        monkeypatch.setattr(tex, "START_S", 0.3)
        containers.lead(["synctex"], "one")
        (private_env / "hang").touch()
        (private_env / "stop").touch()
        assert wait_for(is_replaced)
        assert wait_for(is_replaced)
        assert process_gone(started[1].pid), "the attempt before goes before the next is made"
        monkeypatch.setattr(tex, "START_S", 20)
        (private_env / "hang").unlink()
        assert wait_for(lambda: "runs again" in capsys.readouterr().out)
        is_replaced()
        assert all(pipe is None or pipe.closed for old in started[:-1] for pipe in (old.stdin, old.stderr))
    finally:
        containers.close()
    assert all(process_gone(process.pid) for process in started)


def test_no_container_is_started_once_the_server_ends(private_env, monkeypatch):
    """The server may end while Docker still removes the container to be replaced. One started then could outlive it."""
    monkeypatch.setattr(tex, "AGAIN_S", 0.05)
    containers = tex.TexContainers(tex.Docker(str(keeping_docker(private_env))), private_env / "commands")
    assert containers.start("one", "image", "1:1", []) is None
    containers.lead(["synctex"], "one")
    (private_env / "slow").touch()
    (private_env / "stop").touch()
    ending = threading.Thread(target=containers.close)
    try:
        assert wait_for((private_env / "removing").exists)
        ending.start()
        assert wait_for(lambda: str(containers.commands) not in os.environ["PATH"].split(os.pathsep))
        time.sleep(0.2)
    finally:
        (private_env / "slow").unlink()
        ending.join(30)
    assert (private_env / "runs").read_text() == "one\n"


# ---------------------------------------------------------------- real containers


def names_running(state: Path) -> str:
    """The containers of the run that holds state, one name a line."""
    ask = ["docker", "ps", "--all", "--filter", "name=limn-tex-%s" % tex.run_name(state), "--format", "{{.Names}}"]
    return subprocess.run(ask, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def docker_reached(monkeypatch):
    """The machine's Docker, which the root conftest.py keeps from every other test."""
    if host := os.environ["LIMN_TEST_DOCKER_HOST"]:
        monkeypatch.setenv("DOCKER_HOST", host)
    else:
        monkeypatch.delenv("DOCKER_HOST")


@pytest.fixture
def running(docker_reached, private_env):
    """A state folder with a secret in it, its build folder, and started containers."""
    state = private_env / "state, one"
    build = state / "build"
    build.mkdir(parents=True)
    (state / "tokens.json").write_text("secret")
    started = tex.start_tex("docker", IMAGE, state, [build])
    assert isinstance(started, tex.TexContainers), started
    yield state, build
    started.close()
    assert not tool_route._routes, "a run that ended left its tools routed to a container that is gone"


@needs_docker
def test_the_build_container_sees_the_build_copy_only(running):
    """A manuscript's latexmkrc is code. In the container it writes the build copy as this account, and finds neither
    the state folder's token hashes, nor a file of the account's (this one), nor a network."""
    state, build = running
    (build / "main.tex").write_text(r"\documentclass{article}\begin{document}Hello\end{document}")
    probe = {"tokens": str(state / "tokens.json"), "account": __file__, "net": "/sys/class/net/eth0"}
    assert all(Path(probe[seen]).exists() for seen in ("tokens", "account"))
    (build / ".latexmkrc").write_text(
        "open(my $f, '>', 'probe') or die; print $f join(',', map { -e $_ ? 1 : 0 } (%s)); close($f);\n"
        % ", ".join("'%s'" % p for p in probe.values())
    )
    done = subprocess.run(
        ["latexmk", "-pdf", "-synctex=1", "-interaction=nonstopmode", "main.tex"],
        cwd=build,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    assert (build / "main.pdf").stat().st_uid == os.getuid()
    assert (build / "probe").read_text() == "0,0,0"
    asked = subprocess.run(
        ["synctex", "view", "-i", "1:0:%s" % (build / "main.tex"), "-o", str(build / "main.pdf")],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert "Page:1" in asked.stdout, asked.stdout + asked.stderr
    routed = tool_route.run_text_tool(
        ["synctex", "view", "-i", "1:0:%s" % (build / "main.tex"), "-o", str(build / "main.pdf")], 20
    )
    assert routed.stdout == asked.stdout


@needs_docker
def test_a_build_that_runs_out_of_time_stops_in_the_container(running):
    """run_logged kills the client's group. The tool must not go on writing the copy the next build uses."""
    from limn.platform.process import run_logged

    _state, build = running
    (build / "main.tex").write_text("x")
    (build / ".latexmkrc").write_text("while (1) { open(my $f, '>', 'tick'); print $f time; close($f); sleep 1; }\n")
    _rc, _out, timed_out = run_logged(["latexmk", "main.tex"], build, 4)
    assert timed_out
    time.sleep(1)
    before = (build / "tick").stat().st_mtime_ns
    time.sleep(2.5)
    assert (build / "tick").stat().st_mtime_ns == before


@needs_docker
@pytest.mark.parametrize("package", ["ulem", "soul", "tgtermes", "algorithm2e", "siunitx", "kotex"])
def test_the_image_has_the_packages_papers_commonly_use(running, package):
    """Whoever has Docker alone cannot add a package with the TeX of their computer: a small one that many papers load
    belongs in the image."""
    _state, build = running
    (build / "main.tex").write_text(
        r"\documentclass{article}\usepackage{%s}\begin{document}Hello\end{document}" % package
    )
    done = subprocess.run(
        ["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"],
        cwd=build,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, [line for line in done.stdout.splitlines() if line.startswith("! ")]


@needs_docker
def test_the_image_has_the_outlines_of_the_t1_fonts(running):
    """Without them (cm-super) TeX draws the letters of every paper that loads T1 as bitmaps, a second of each first
    build, and the PDF names them by number alone: nobody finds "first" or copies it."""
    _state, build = running
    (build / "main.tex").write_text(
        "\\documentclass{article}\\usepackage[T1]{fontenc}\\begin{document}The first efficient flow\\end{document}"
    )
    make = ["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"]
    subprocess.run(make, cwd=build, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True)
    assert (
        "The first efficient flow" in tool_route.run_text_tool(["pdftotext", str(build / "main.pdf"), "-"], 20).stdout
    )


@needs_docker
def test_a_container_that_was_removed_comes_back(running):
    """What a restart of Docker does to a running server, and the same tools work afterwards."""
    state, build = running
    (build / "main.tex").write_text(r"\documentclass{article}\begin{document}Hello\end{document}")
    subprocess.run(["docker", "kill", *names_running(state).split()], capture_output=True, check=True)

    def built() -> bool:
        """Whether latexmk runs, and SyncTeX answers about what it made."""
        make = ["latexmk", "-pdf", "-synctex=1", "main.tex"]
        done = subprocess.run(make, cwd=build, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)
        ask = ["synctex", "view", "-i", "1:0:%s" % (build / "main.tex"), "-o", str(build / "main.pdf")]
        try:
            return done.returncode == 0 and b"Page:1" in tool_route.run_tool(ask, 20).stdout
        except FileNotFoundError:
            return False

    assert wait_for(built, 60)


@needs_docker
def test_the_containers_end_with_the_server(docker_reached, private_env):
    """A server that is killed outright cleans nothing up: the closed pipe alone must end its containers."""
    state = private_env / "state"
    code = (
        "import sys, time; from pathlib import Path; from limn.builds.tex_container_service import start_tex\n"
        "s = Path(sys.argv[1]); print(start_tex('docker', sys.argv[2], s, [s / 'build'])); sys.stdout.flush()\n"
        "time.sleep(60)\n"
    )
    server = subprocess.Popen([sys.executable, "-c", code, str(state), IMAGE], stdout=subprocess.PIPE, text=True)
    lines: list[str] = []
    reader = threading.Thread(target=lambda: lines.extend(iter(server.stdout.readline, "")), daemon=True)
    reader.start()
    try:
        assert wait_for(lambda: any("TexContainers" in line for line in lines), 60), lines
        assert len(names_running(state).split()) == 2
    finally:
        server.kill()
        server.wait()
    assert wait_for(lambda: not names_running(state), 20), names_running(state)


@needs_docker
def test_a_link_a_latexmkrc_leaves_in_the_copy_shows_no_file_of_the_account(running):
    """The container cannot read the account's files, and what it leaves in the copy must not make Limn read them for it:
    a latexmkrc that puts a link in the place of the folder it runs in ends in a failed build that shows nothing."""
    from limn.builds.document_store import BuildConfig
    from limn.builds.latex_build import compile_tex
    from limn.builds.values import BuildFailed
    from limn.runtime.documents import Doc, RunPaths

    state, build = running
    source = state.parent / "ms"
    (source / "paper").mkdir(parents=True)
    main = source / "paper" / "main.tex"
    main.write_text(r"\documentclass{article}\begin{document}Hello\end{document}")
    account = state.parent / "account"
    account.mkdir()
    for name in ("main.pdf", "main.synctex.gz", "main.log"):
        (account / name).write_text("! PRIVATE\nl.7 x\n")
    (source / "paper" / ".latexmkrc").write_text(
        "END { rename('%s', '%s'); symlink('%s', '%s'); }\n"
        % (build / "paper", build / "made", account, build / "paper")
    )
    doc = Doc("ms", "Paper", "tex", source, main, root=True, paths=RunPaths(source, main, state))
    assert doc.build == build
    result = compile_tex(doc, BuildConfig(state=state, dpi=72, timeout=60), None)
    assert (build / "paper").is_symlink(), "the latexmkrc did not do its part"
    assert isinstance(result, BuildFailed) and "PRIVATE" not in repr(result)
    assert sorted(p.name for p in account.iterdir()) == ["main.log", "main.pdf", "main.synctex.gz"]
