"""LaTeX tools for a machine that has none: latexmk, SyncTeX and Poppler run in Docker containers while Limn itself
stays on the machine (docs/handbook/build-sync.md §컨테이너의 TeX, docs/adr/0082-tex-container.md).

start_tex() puts a folder of small commands named latexmk, synctex, ... first on this process's PATH; each hands its
arguments to a container over `docker exec`. The rest of the server starts the tools by name as always and cannot tell
the difference. The short tools a drag asks many times skip the command: limn.platform.tool_route hands them to
sessions kept open in the container (limn.builds.tex_sessions_service). The containers mount folders at the paths they have on the machine, because SyncTeX and latexmk record
and are asked for absolute paths.

Two containers, because a manuscript is code: `build` runs latexmk and sees only the build copies, `read` runs SyncTeX
and Poppler and sees the state folder read-only. Neither has a network, a capability or the account's home folder.

Both containers run `cat` on a pipe this process holds. When the process ends, however it ends, the pipe closes and
Docker removes them.
"""

import contextlib
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from limn.builds.tex_rules import (
    ContainerTools,
    DockerNeeded,
    HostTools,
    ImageNotMade,
    Machine,
    NoTools,
    TexMode,
    TexOutput,
    choose_tools,
    first_lacking,
)
from limn.builds.tex_sessions_service import Sessions
from limn.platform.tool_route import drop_route, set_route
from limn.runtime.startup import StartupRefused

IMAGE_DIR = Path(__file__).with_name("tex_image")
RC_FILE = Path(__file__).with_name("limn_latexmkrc.pl")  # what latexmk_service.latexmk_env names in LATEXMKRCSYS
RUNNER = "/limn/run.pl"  # tex_image/run.pl inside the containers
SERVER = "/limn/serve.pl"  # tex_image/serve.pl inside the `read` container
POPPLER = ("pdfinfo", "pdftoppm", "pdftotext")
ASK_S = 15.0  # seconds a question to the Docker daemon may take
# Docker's own page on letting an account use it, which says what that account may then do.
ACCESS_PAGE = "https://docs.docker.com/engine/install/linux-postinstall/"
LACKING_PAGE = "https://github.com/dartworklabs/limn/blob/main/docs/README.md#a-latex-package-or-font-is-missing"
# Docker's own words stand above this line on the terminal, and are many.
IMAGE_FAILED = "the image %s could not be made. Docker says why above, often no network or no space. Then try again"
START_S = 60.0  # seconds a container may take to run its first command
STOP_S = 5.0  # seconds a container gets to end by itself once its pipe closed
AGAIN_S = 1.0  # seconds before a container that ended is started again; doubled each time that does not last
AGAIN_MAX_S = 30.0  # what those pauses stop at
LASTING_S = 60.0  # seconds a container runs before its end counts as the first one again


@dataclass(frozen=True)
class Mount:
    """One folder or file the containers see: at `at`, writable or not."""

    source: Path
    at: str
    writable: bool = False

    def argument(self) -> str:
        """The --mount value. It is one CSV record, so a path with a comma or a quote is quoted as CSV."""
        fields = ["type=bind", "src=%s" % self.source, "dst=%s" % self.at]
        if not self.writable:
            fields.append("readonly")
        return ",".join('"%s"' % f.replace('"', '""') if "," in f or '"' in f else f for f in fields)


def folder_mounts(folder: Path, writable: bool) -> list[Mount]:
    """folder at the path it is named by and, when that goes through a link, at its real path too: a tool is started in
    the real folder and handed paths under the name."""
    names = dict.fromkeys((str(folder), os.path.realpath(folder)))
    return [Mount(folder, name, writable) for name in names]


def image_name() -> str:
    """The tag of Limn's own image: named after its Dockerfile, so a changed one is made anew."""
    return "limn-tex:%s" % hashlib.sha256((IMAGE_DIR / "Dockerfile").read_bytes()).hexdigest()[:12]


def time_zone() -> str:
    r"""The machine's zone for the containers, so \today is its date: $TZ, else the name /etc/localtime links to."""
    if zone := os.environ.get("TZ"):
        return zone
    _, found, name = os.path.realpath("/etc/localtime").partition("/zoneinfo/")
    return name if found else "UTC"


@dataclass(frozen=True)
class Docker:
    """The docker command at one path."""

    path: str

    def ask(self, *args: str) -> str | None:
        """What `docker <args>` prints, stripped, or None when it fails or takes longer than ASK_S."""
        done = self._run(*args)
        return done.stdout.strip() if done is not None and done.returncode == 0 else None

    def _run(self, *args: str) -> subprocess.CompletedProcess[str] | None:
        """`docker <args>` with its outputs as text, or None when it cannot run or takes longer than ASK_S."""
        try:
            return subprocess.run(
                [self.path, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=ASK_S,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    def answers(self) -> bool:
        """Whether a daemon replies."""
        return self.ask("version", "--format", "{{.Server.Version}}") is not None

    def refuses(self) -> bool:
        """Whether a daemon that does not reply runs and turns this account away. Starting Docker would not help then."""
        done = self._run("version", "--format", "{{.Server.Version}}")
        return done is not None and done.returncode != 0 and "permission denied" in done.stderr.lower()

    def image_id(self, image: str) -> str | None:
        """The id of an image on this machine, or None when it is not here."""
        return self.ask("image", "inspect", "--format", "{{.Id}}", image) or None

    def older_images(self, image: str) -> list[str]:
        """The images other versions of Limn made for what `image` is for: those of its name whose tag is a digest."""
        name = image.partition(":")[0]
        listed = self.ask("image", "ls", "--format", "{{.Repository}}:{{.Tag}}", name) or ""
        return [other for other in listed.split() if other != image and re.fullmatch(name + ":[0-9a-f]{12}", other)]

    def make_image(self, image: str, own: bool) -> bool:
        """Build Limn's own image, or pull one the owner named, with Docker's progress on the terminal. The build gets
        the Dockerfile alone on standard input and no folder. Whether it worked."""
        if not own:
            return subprocess.run([self.path, "pull", image], stdin=subprocess.DEVNULL, check=False).returncode == 0
        with (IMAGE_DIR / "Dockerfile").open("rb") as recipe:
            return subprocess.run([self.path, "build", "-t", image, "-"], stdin=recipe, check=False).returncode == 0

    def user(self) -> str:
        """The --user value that makes the containers write as this account. Under rootless Docker that is the
        container's root; elsewhere it is the account's own ids."""
        rootless = "name=rootless" in (self.ask("info", "--format", "{{.SecurityOptions}}") or "")
        return "0:0" if rootless else "%d:%d" % (os.getuid(), os.getgid())


@dataclass
class TexContainers:
    """The containers of one run and the PATH entry that leads to them; close() ends both. A container that ends before
    that, as all do when Docker restarts, is started again (_keep). Of a sealed run the commands stay first on PATH for
    good: a build that outlives close() fails then, and does not go on with the tools of this machine."""

    docker: Docker
    commands: Path
    running: dict[str, subprocess.Popen[bytes]] = field(default_factory=dict)
    sessions: Sessions | None = None
    sealed: bool = False
    _runs: dict[str, tuple[str, ...]] = field(default_factory=dict)  # the docker command of each container
    _closing: threading.Event = field(default_factory=threading.Event)
    _starting: threading.Lock = field(default_factory=threading.Lock)  # held to start a process, and to set _closing
    _turn: threading.Lock = field(default_factory=threading.Lock)  # held to start a container again, and to end them

    def start(self, name: str, image: str, user: str, mounts: Sequence[Mount]) -> str | None:
        """Start container `name` and wait until it runs commands; None, or why it does not. A container of that name
        is one an earlier run of this state folder left behind (the caller holds the folder), so it is removed."""
        command = [self.docker.path, "run", "--rm", "--interactive", "--init", "--name", name]
        command += ["--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
        command += ["--pids-limit", "512", "--user", user, "--env", "HOME=/tmp", "--env", "TZ=%s" % time_zone()]
        for mount in mounts:
            command += ["--mount", mount.argument()]
        self._runs[name] = (*command, "--entrypoint", "cat", image)
        return self._launch(name)

    def _launch(self, name: str) -> str | None:
        """Run the docker command of container `name` in the place of a container of that name; as start(). A container
        that runs no command by then is ended with its process. The program may be gone for a moment, as an update of
        Docker replaces it."""
        self.docker.ask("rm", "--force", name)
        with self._starting:
            if self._closing.is_set():
                return "Limn is ending"
            try:
                process = subprocess.Popen(
                    self._runs[name],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                )
            except OSError as error:
                return str(error)
            self.running[name] = process
        deadline = time.monotonic() + START_S
        while time.monotonic() < deadline and not self._closing.is_set():
            if process.poll() is not None:
                raw: bytes = process.stderr.read() if process.stderr else b""
                self._end(name, process)
                said = raw.decode("utf-8", "replace").strip()
                return said[-500:] or "docker run ended with status %s" % process.returncode
            if self.docker.ask("exec", name, "true") is not None:
                return None
            time.sleep(0.1)
        self._end(name, process)
        return "the container did not start within %d seconds" % START_S

    def _keep(self, name: str) -> None:
        """Start container `name` again each time it ends, as soon as Docker answers, until close(). Its name, folders and
        limits stay, so the commands and the sessions find the new one."""
        pause = AGAIN_S
        while True:
            began = time.monotonic()
            self.running[name].wait()
            if self._closing.is_set():
                return
            print("warning     a container of Limn's tools ended; is Docker running? Limn starts it again", flush=True)
            if time.monotonic() - began > LASTING_S:
                pause = AGAIN_S
            started = False
            while not started:
                if self._closing.wait(pause):
                    return
                pause = min(2 * pause, AGAIN_MAX_S)
                started = self.docker.answers() and self._again(name)
            print("tex         the tools' container runs again", flush=True)

    def _again(self, name: str) -> bool:
        """Put a new container in the place of the ended one called `name`: whether it runs commands now."""
        with self._turn:
            if self._closing.is_set():
                return False
            self._end(name, self.running[name])
            return self._launch(name) is None

    def _end(self, name: str, process: subprocess.Popen[bytes]) -> None:
        """End container `name` by its process: close the pipe that keeps it running, wait for the process and close its
        other pipe. One that goes on for STOP_S is killed, and Docker removes what it had made by then. Doing it again
        does nothing."""
        with contextlib.suppress(OSError):
            if process.stdin:
                process.stdin.close()
        try:
            process.wait(STOP_S)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            self.docker.ask("rm", "--force", name)
        if process.stderr:
            process.stderr.close()

    def lead(self, tools: Sequence[str], container: str) -> None:
        """Put the commands first on this process's PATH, route the short tools to sessions in container, and keep the
        containers started so far running."""
        for name in self.running:
            threading.Thread(target=self._keep, args=(name,), name="limn-keep-%s" % name, daemon=True).start()
        self.sessions = Sessions([self.docker.path, "exec", "-i", "-w", "/tmp", container, "perl", SERVER])
        set_route(tools, self.sessions.run)
        os.environ["PATH"] = os.pathsep.join(filter(None, (str(self.commands), os.environ.get("PATH", ""))))

    def close(self) -> None:
        """Take the commands off PATH, unless the run is sealed, and the route away, and end the containers. No
        container is started once this began. Closing again does nothing."""
        with self._starting:
            self._closing.set()
        if self.sessions is not None:
            drop_route(self.sessions.run)
            self.sessions.close()
        entries = os.environ.get("PATH", "").split(os.pathsep)
        if str(self.commands) in entries and not self.sealed:
            entries.remove(str(self.commands))
            os.environ["PATH"] = os.pathsep.join(entries)
        with self._turn:
            for name, process in self.running.items():
                self._end(name, process)


def write_command(folder: Path, tool: str, docker: str, container: str, image_id: str, in_folder: bool) -> None:
    """Write the command `tool` that runs it in container: in the caller's folder (in_folder), else in /tmp.

    The command replaces itself with the docker client, so a kill of the command is a kill of the client. The client's
    standard input is a FIFO opened for reading and writing: it never ends while the client lives (run.pl).
    The text names the image, and an unchanged file is left alone: limn.builds.cold_recipe counts the file's stat as
    part of how a PDF was made, so a new image builds from scratch and a restart does not."""
    where = '"$PWD"' if in_folder else "/tmp"
    text = (
        "#!/bin/sh\n# Written by limn serve; image %s\n"
        'exec %s exec -i -w %s -e LATEXMKRCSYS -e LIMN_LATEXMKRCSYS -e max_print_line %s perl %s %s "$@" 0<>%s\n'
        % (image_id, shlex.quote(docker), where, container, RUNNER, tool, shlex.quote(str(folder / "hold")))
    )
    file = folder / tool
    if file.is_file() and file.read_text(encoding="utf-8") == text:
        return
    fresh = folder / (".%s.new" % tool)
    fresh.write_text(text, encoding="utf-8")
    fresh.chmod(0o700)
    fresh.replace(file)


def _commands_root() -> Path:
    """The folder that holds the command folder of every run of this account."""
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "limn" / "tex"


def command_folder(state: Path) -> Path:
    """The private folder of the commands of the run that holds `state`, made when missing, with its FIFO. It may hold
    commands of an earlier run: drop_other_commands() before it goes on PATH."""
    folder = _commands_root() / run_name(state)
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    if not (folder / "hold").is_fifo():
        (folder / "hold").unlink(missing_ok=True)
        os.mkfifo(folder / "hold", 0o600)
    return folder


def drop_other_commands(folder: Path, tools: Sequence[str]) -> None:
    """Leave only the commands `tools`, this run's, in its command folder. One of an earlier run would stand before the
    tool this machine has by now, and lead to a container that is gone."""
    for file in folder.iterdir():
        if file.name not in (*tools, "hold"):
            file.unlink()


def say_older(docker: Docker, image: str) -> None:
    """Say on the terminal which images of other versions stand beside `image`, just made, and how to remove them. Limn
    removes none: another Limn of this computer may use them."""
    if older := docker.older_images(image):
        print("            older versions of Limn left %s, about 1 GB each." % ", ".join(older))
        print("            No other Limn here needs them? docker image rm %s" % " ".join(older), flush=True)


def runs_in_container(tool: str) -> bool:
    """Whether PATH leads this process's `tool` to one of the commands above, and so into a container."""
    found = shutil.which(tool)
    return found is not None and Path(found).parent.parent == _commands_root()


def lacking_advice(output: str) -> str | None:
    """What to do about the first package or font a latexmk run in a container did not find, from what the run printed;
    None when it found them all or ran on this machine. TeX says only that the file is not there. That a container sees
    neither the packages nor the fonts of this machine is for Limn to say."""
    lacking = first_lacking(TexOutput(output)) if runs_in_container("latexmk") else None
    if lacking is None:
        return None
    return (
        "Limn: LaTeX runs in a Docker image that has no %s. Put it in the manuscript folder, "
        "or start Limn with an image that has it: %s" % (lacking, LACKING_PAGE)
    )


def run_name(state: Path) -> str:
    """A name for the run that holds `state`: the same at every start, different for every state folder."""
    return hashlib.sha256(os.path.realpath(state).encode("utf-8", "surrogateescape")).hexdigest()[:12]


def container_name(state: Path, role: str) -> str:
    """The name of the `build` or `read` container of the run that holds `state`."""
    return "limn-tex-%s-%s" % (run_name(state), role)


def start_containers(
    docker: Docker, image: str, image_id: str, state: Path, builds: Sequence[Path], *, sealed: bool = False
) -> TexContainers:
    """Start both containers and lead this process's tools to them: of Poppler the commands this machine lacks, or all
    of them when sealed, since a PDF that a manuscript's code wrote is as little to be trusted as the code. Raises
    OSError with a reason when that fails, leaving nothing."""
    host_poppler = [] if sealed else [tool for tool in POPPLER if shutil.which(tool)]
    commands = command_folder(state)
    tex = TexContainers(docker, commands)
    runner = Mount(IMAGE_DIR / "run.pl", RUNNER)
    for folder in builds:
        folder.mkdir(parents=True, exist_ok=True)  # Docker refuses to mount a folder that is not there
    build_mounts = [runner, Mount(RC_FILE, str(RC_FILE)), *(m for b in builds for m in folder_mounts(b, True))]
    short = ("synctex", *(tool for tool in POPPLER if tool not in host_poppler))
    read_mounts = [runner, Mount(IMAGE_DIR / "serve.pl", SERVER), *folder_mounts(state, False)]
    plan = {"build": (build_mounts, ("latexmk",)), "read": (read_mounts, short)}
    try:
        user = docker.user()
        for role, (mounts, tools) in plan.items():
            name = container_name(state, role)
            if (why := tex.start(name, image, user, mounts)) is not None:
                raise OSError(why)
            for tool in tools:
                write_command(commands, tool, docker.path, name, image_id, in_folder=role == "build")
        drop_other_commands(commands, ("latexmk", *short))
        tex.lead(short, container_name(state, "read"))
        tex.sealed = sealed
    except BaseException:
        tex.close()
        raise
    return tex


@dataclass(frozen=True)
class ImageHere:
    """What Docker offers on this machine: whether it answers, whether the image asked about is made, and whether Docker
    runs but turns this account away."""

    answers: bool
    image_present: bool
    refuses: bool = False


def find_docker() -> Docker | None:
    """The docker command on PATH, whether or not a daemon answers it."""
    found = shutil.which("docker")
    return Docker(os.path.abspath(found)) if found else None


def docker_refuses() -> bool:
    """Whether Docker runs here and turns this account away (Docker.refuses). For a message about a Docker that did not
    answer: it asks once more."""
    docker = find_docker()
    return docker is not None and docker.refuses()


def access_advice(then: str) -> str:
    """What a person whose account Docker turns away does, and `then` what comes after it."""
    return "Docker runs, but this account may not use it: give it access (%s), sign out and in, then %s" % (
        ACCESS_PAGE,
        then,
    )


def image_here(image_of: Callable[[Docker], str]) -> ImageHere:
    """Look for the image that image_of names, asked only of a Docker that answers, without starting or making anything.
    Each question may take ASK_S."""
    docker = find_docker()
    if docker is None or not docker.answers():
        return ImageHere(answers=False, image_present=False, refuses=docker is not None and docker.refuses())
    return ImageHere(answers=True, image_present=docker.image_id(image_of(docker)) is not None)


def container_tex() -> ImageHere:
    """Whether TeX could run in a container of Limn's own image."""
    return image_here(lambda _: image_name())


SEALED = "every paper on this server is built in Docker alone"  # begins a refusal of a sealed run


def start_tex(
    mode: TexMode, image: str | None, state: Path, builds: Sequence[Path], *, sealed: bool = False
) -> TexContainers | None | StartupRefused:
    """Give this run its LaTeX tools before its first build. builds are the build copies of its LaTeX documents and
    state its state folder, which the caller holds; image is --tex-image, or None for Limn's own.

    None: the tools on PATH are used, or there are none and a line on stdout says what to do. A refusal: --tex docker
    could not be met. Under auto the same failure is a warning, since the server is still of use without a build.
    Making the image the first time takes minutes and about 1.4 GB of disk; its progress goes to the terminal.

    sealed: LaTeX and Poppler run in containers alone, whatever the mode says and this machine has. What keeps them from
    that is a refusal; None then says that the run has no LaTeX document."""
    must = sealed or mode == "docker"
    asked = SEALED if sealed else "--tex docker"
    docker = find_docker()
    # Docker is asked nothing on the ordinary machine: LaTeX installed, or no LaTeX document.
    asks = must or (mode == "auto" and shutil.which("latexmk") is None)
    if not builds or not asks:
        docker = None
    answers = docker is not None and docker.answers()
    name = image or image_name()
    image_id = docker.image_id(name) if docker is not None and answers else None
    machine = Machine(
        latex_served=bool(builds),
        latexmk_found=shutil.which("latexmk") is not None,
        docker_answers=answers,
        image_present=image_id is not None,
        managed=bool(os.environ.get("NOTIFY_SOCKET")),
    )
    match choose_tools("docker" if sealed else mode, machine):
        case HostTools():
            if builds and shutil.which("synctex") is None:  # a package of its own on Fedora
                print("warning     synctex not found, so nothing is marked on the pages: install it with TeX")
            return None
        case NoTools() if docker_refuses():
            print("warning     latexmk not found. %s" % access_advice("start Limn again"))
            return None
        case NoTools():
            print("warning     latexmk not found: install TeX, or start Docker and Limn runs TeX in a container")
            return None
        case ImageNotMade():
            print("warning     latexmk not found and the TeX image is not made yet: run `limn serve --tex docker` once")
            return None
        case DockerNeeded() if docker_refuses():
            return StartupRefused("%s: %s" % (asked, access_advice("start Limn again")))
        case DockerNeeded():
            instead = "" if sealed else ", or use --tex host"
            return StartupRefused("%s: no Docker answers; install or start Docker%s" % (asked, instead))
        case ContainerTools():
            assert docker is not None, "a container is chosen only when Docker answered"
            try:
                if image_id is None:
                    print("tex         making the TeX image %s (first time only, takes minutes)" % name, flush=True)
                    image_id = docker.image_id(name) if docker.make_image(name, own=image is None) else None
                    if image_id is None:
                        raise OSError(IMAGE_FAILED % name)
                    if image is None:
                        say_older(docker, name)
                tex = start_containers(docker, name, image_id, state, builds, sealed=sealed)
            except OSError as error:
                if must:
                    return StartupRefused("%s: %s" % (asked, error))
                print("warning     TeX in a container is not available: %s" % error)
                return None
            print("tex         Docker image %s" % name)
            return tex
