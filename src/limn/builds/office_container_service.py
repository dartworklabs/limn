"""The tools for HWP and Word documents: found on this machine, or run in a container of Limn's own image
(docs/handbook/build-sync.md §HWP·Word 문서, docs/adr/0090-office-documents.md).

Each document is drawn by one container that lives as long as the drawing and sees one folder: the build's temporary
folder with the copy of the document. It has no network and no capability, as the TeX containers.
"""

import contextlib
import hashlib
import os
import shutil
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias, overload

from limn.builds.office_rules import MakeImage, NeedDocker, OfficeMachine, UseContainer, UseHost, choose_office_tools
from limn.builds.tex_container_service import (
    ACCESS_PAGE,
    IMAGE_DIR as TEX_IMAGE_DIR,
    IMAGE_FAILED,
    POPPLER,
    RUNNER,
    SEALED,
    SERVER,
    Docker,
    ImageHere,
    Mount,
    TexContainers,
    access_advice,
    command_folder,
    container_name,
    docker_refuses,
    drop_other_commands,
    find_docker,
    folder_mounts,
    image_here,
    image_name as tex_image_name,
    say_older,
    time_zone,
    write_command,
)
from limn.platform.process import run_logged
from limn.platform.tool_route import route_of
from limn.runtime.documents import DocKind
from limn.runtime.startup import StartupRefused

IMAGE_DIR = Path(__file__).with_name("office_image")
SCRIPT = IMAGE_DIR / "make.sh"
SETUP = "limn para setup"  # the command that makes the image
OfficeKind: TypeAlias = Literal["hwp", "word"]
WRITERS = ("soffice", "libreoffice")  # one of them is enough
# Documents that need Poppler and nothing else that an image has. LaTeX is not one: --tex says where its tools run.
PAGE_KINDS = frozenset[DocKind](("pdf", "figure", "typst"))


def image_name() -> str:
    """The tag of the image: named after its Dockerfile, so a changed one is made anew."""
    return "limn-office:%s" % hashlib.sha256((IMAGE_DIR / "Dockerfile").read_bytes()).hexdigest()[:12]


def docker_here() -> Docker | None:
    """The docker command when its daemon answers, else None."""
    docker = find_docker()
    return docker if docker is not None and docker.answers() else None


def container_office() -> ImageHere:
    """Whether the tools for HWP and Word documents could run in a container of the image."""
    return image_here(lambda _: image_name())


def container_poppler() -> ImageHere:
    """Whether Poppler could run in a container of one of Limn's images."""
    return image_here(_poppler_image)


def _poppler_image(docker: Docker) -> str:
    """The image to run Poppler from: the TeX image when it alone is made, since both have Poppler, else the other,
    which is the smaller one to make."""
    office, tex = image_name(), tex_image_name()
    return tex if docker.image_id(office) is None and docker.image_id(tex) is not None else office


def host_has(kind: OfficeKind) -> bool:
    """Whether the tools for documents of this kind are all on PATH."""
    if kind == "hwp":
        digests = any(shutil.which(tool) for tool in ("sha256sum", "shasum"))  # macOS has the second
        return digests and all(shutil.which(tool) for tool in ("rhwp", "pdfunite"))
    return shutil.which("pdftohtml") is not None and any(shutil.which(tool) for tool in WRITERS)


@dataclass(frozen=True)
class OnHost:
    """The tools on PATH."""

    def names(self) -> str:
        """What the drawing depends on besides the document: the tools as they are now."""
        found = [shutil.which(tool) for tool in ("rhwp", "pdfunite")]
        return "host %s" % [(path, os.stat(path).st_mtime_ns) for path in found if path]

    def run(self, script: Path, arguments: Sequence[str], folder: Path, seconds: int) -> tuple[int | None, str, bool]:
        """Run the shell script on folder: its status, what it printed, and whether time ran out."""
        return run_logged(
            ["sh", str(script), *_placed(arguments, str(folder))], folder, seconds, stdin=subprocess.DEVNULL
        )


# What runs /script.sh in a container and ends with its status, or as soon as the container's input ends. Nothing is
# written to that input: it is a pipe that Limn holds through docker's client, so its end says that one of the two is
# gone, and killing the client alone would leave the container running. The kill ends every process but the
# container's first one (--init), which goes when the shell has.
ENDS_WITH_LIMN = """exec 3<&0
sh /script.sh "$@" < /dev/null 3<&- &
work=$!
(cat <&3 > /dev/null; kill -KILL -1) &
exec 3<&-
wait "$work"
"""


@dataclass(frozen=True)
class InContainer:
    """The tools of the image, in a container for each run."""

    docker: Docker
    image: str
    image_id: str

    def names(self) -> str:
        """What the drawing depends on besides the document: the image."""
        return self.image_id

    def run(self, script: Path, arguments: Sequence[str], folder: Path, seconds: int) -> tuple[int | None, str, bool]:
        """Run the shell script on folder in a new container, which is removed however the run ends, that of a server
        that is killed included (ENDS_WITH_LIMN)."""
        name = "limn-office-%s" % hashlib.sha256(os.path.realpath(folder).encode()).hexdigest()[:16]
        command = [self.docker.path, "run", "--rm", "--interactive", "--init", "--name", name, "--network", "none"]
        command += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "512"]
        command += ["--user", self.docker.user(), "--env", "HOME=/tmp", "--env", "TZ=%s" % time_zone()]
        command += [
            "--mount",
            Mount(folder, "/work", True).argument(),
            "--mount",
            Mount(script, "/script.sh").argument(),
        ]
        command += ["--entrypoint", "sh", self.image, "-c", ENDS_WITH_LIMN, "sh", *_placed(arguments, "/work")]
        done = run_logged(command, folder, seconds, stdin=subprocess.PIPE)
        if done[0] != 0:
            self.docker.ask("rm", "--force", name)
        return done


FOLDER = "{folder}"  # stands in a script's arguments for the folder as the script sees it


def _placed(arguments: Sequence[str], folder: str) -> list[str]:
    """The arguments with the folder in its place."""
    return [folder if argument == FOLDER else argument for argument in arguments]


@dataclass(frozen=True)
class NoOfficeTools:
    """There is nothing to run, and what to do about it, for a person."""

    advice: str


OfficeTools: TypeAlias = OnHost | InContainer | NoOfficeTools


def find_tools(kind: OfficeKind) -> OfficeTools:
    """The tools for one document as the machine is now. Docker is asked only when PATH lacks one of them."""
    return _tools(host_has(kind))


def image_tools() -> OfficeTools:
    """The tools of Limn's image, for a document that those on PATH could not draw."""
    return _tools(False)


def _tools(found: bool) -> OfficeTools:
    """What choose_office_tools says for a machine on whose PATH the tools are, or are not, `found`."""
    docker = None if found else docker_here()
    image = image_name()
    image_id = docker.image_id(image) if docker is not None else None
    match choose_office_tools(OfficeMachine(found, docker is not None, image_id is not None)):
        case UseHost():
            return OnHost()
        case UseContainer():
            assert docker is not None and image_id is not None, "a container is chosen only when the image is there"
            return InContainer(docker, image, image_id)
        case MakeImage():
            return NoOfficeTools(
                "문서를 그리는 도구를 아직 준비하지 않았습니다. 터미널에서 `%s`을 한 번 실행하세요." % SETUP
            )
        case NeedDocker() if docker_refuses():
            return NoOfficeTools(
                "문서를 그리는 도구를 Docker에서 돌려야 하는데, 이 계정에 Docker를 쓸 권한이 없습니다. "
                "권한을 준 뒤(%s) 다시 로그인하고 터미널에서 `%s`을 실행하세요." % (ACCESS_PAGE, SETUP)
            )
        case NeedDocker():
            return NoOfficeTools(
                "문서를 그리는 도구가 없습니다. Docker를 설치하고 켠 뒤 터미널에서 `%s`을 실행하세요." % SETUP
            )


def tools_signature(kind: OfficeKind) -> bytes:
    """What draws documents of this kind now: the programs on PATH with their stats, and Limn's image, which draws what
    they cannot - or why there is none. Asks Docker."""
    signature = hashlib.sha256(kind.encode())
    for tool in ("rhwp", "pdfunite", "sha256sum", "shasum", "pdftohtml", *WRITERS):
        found = shutil.which(tool)
        with contextlib.suppress(OSError):
            real = os.path.realpath(found) if found else "-"
            st = os.stat(real) if found else None
            signature.update(repr((tool, real, st and (st.st_ino, st.st_size, st.st_mtime_ns))).encode())
    match image_tools():
        case InContainer(image_id=image_id):
            signature.update(image_id.encode())
        case NoOfficeTools(advice=advice):
            signature.update(advice.encode())
        case OnHost():
            pass
    return signature.digest()


def make_office_image(docker: Docker) -> str | None:
    """Make the image when it is not there, with Docker's progress on the terminal: its id, or None when that failed."""
    image = image_name()
    if (present := docker.image_id(image)) is not None:
        return present
    with (IMAGE_DIR / "Dockerfile").open("rb") as recipe:
        done = subprocess.run([docker.path, "build", "-t", image, "-"], stdin=recipe, check=False)
    if done.returncode != 0:
        return None
    say_older(docker, image)
    return docker.image_id(image)


def set_up_office() -> str | None:
    """Make the image now, for `limn para setup`: None, or why there is none, for a person."""
    docker = docker_here()
    if docker is None and docker_refuses():
        return access_advice("try again")
    if docker is None:
        return "Docker does not answer: install it or start it, then try again"
    print("making the image %s (takes minutes the first time)" % image_name(), flush=True)
    if make_office_image(docker) is None:
        return IMAGE_FAILED % image_name()
    print("the image %s is ready" % image_name())
    return None


@overload
def start_office(served: Iterable[DocKind], state: Path, *, sealed: Literal[False] = False) -> TexContainers | None: ...
@overload
def start_office(served: Iterable[DocKind], state: Path, *, sealed: bool) -> TexContainers | None | StartupRefused: ...
def start_office(
    served: Iterable[DocKind], state: Path, *, sealed: bool = False
) -> TexContainers | None | StartupRefused:
    """Get this run ready for its HWP and Word documents, and for those that need Poppler alone (PAGE_KINDS), before the
    first build; served are the kinds of its documents and state its state folder, which the caller holds.

    A person at a terminal gets the image made here the first time. A server that a service manager started only says
    which command makes it, because nobody would see why the start takes minutes. On a machine without Poppler, which
    draws the pages and reads a drag's words, those commands lead to a container of the image. Never a refusal: the
    other documents are served all the same.

    sealed: nothing on PATH counts, and a run that cannot draw a page in a container is refused (_start_sealed). Asked
    after start_tex, whose containers have Poppler too."""
    kinds = set(served)
    office: set[OfficeKind] = {kind for kind in kinds if kind == "hwp" or kind == "word"}
    if sealed:
        return _start_sealed(bool(office), bool(office or kinds & PAGE_KINDS), state)
    lacking = [kind for kind in office if not host_has(kind)]
    poppler = [tool for tool in POPPLER if shutil.which(tool) is None]
    if not lacking and not (poppler and (office or kinds & PAGE_KINDS)):
        return None
    docker = docker_here()
    if docker is None:
        if docker_refuses():
            then = "run `%s`" % SETUP if office else "start Limn again"
            print("warning     the tools for this document are not here. %s" % access_advice(then))
        elif office:
            print("warning     HWP and Word documents need Docker: start it, then run `%s`" % SETUP)
        else:
            print(
                "warning     Poppler not found, so no page can be shown: install it, or start Docker and run Limn again"
            )
        return None
    image = image_name() if office else _poppler_image(docker)
    image_id = docker.image_id(image)
    if image_id is None:
        if os.environ.get("NOTIFY_SOCKET"):
            needs = "HWP and Word documents" if office else "PDF pages"
            print("warning     the image for %s is not made yet: run `%s` once" % (needs, SETUP))
            return None
        print("office      making the image %s (first time only, takes minutes)" % image, flush=True)
        image_id = make_office_image(docker)
    if image_id is None:
        print("warning     %s" % (IMAGE_FAILED % image))
        return None
    print("office      Docker image %s" % image)
    if not poppler:
        return None
    try:
        return _start_poppler(docker, image, image_id, state, poppler)
    except OSError as error:
        print("warning     Poppler in a container is not available: %s" % error)
        return None


def _start_sealed(office: bool, pages: bool, state: Path) -> TexContainers | None | StartupRefused:
    """start_office for a sealed run with HWP or Word documents (office) or others whose pages Poppler draws (pages).
    The image that draws HWP and Word documents is made ready as ever, and without it such a document says on its own
    screen what it needs. A run that has no Poppler in a container is refused, since its pages would be drawn by this
    machine's."""
    poppler = pages and any(route_of(tool) is None for tool in POPPLER)  # start_tex leads them to its own
    if not office and not poppler:
        return None
    docker = docker_here()
    if docker is None:
        advice = access_advice("start Limn again") if docker_refuses() else "no Docker answers; install or start Docker"
        return StartupRefused("%s: %s" % (SEALED, advice))
    why = None
    if office or docker.image_id(_poppler_image(docker)) is None:
        why = _ready_image(docker)
    image = _poppler_image(docker)
    image_id = docker.image_id(image)
    if why is not None:
        print("warning     %s" % why)
    if not poppler:
        return None
    if image_id is None:
        return StartupRefused("%s: %s" % (SEALED, why or IMAGE_FAILED % image))
    try:
        return _start_poppler(docker, image, image_id, state, POPPLER, sealed=True)
    except OSError as error:
        return StartupRefused("%s: %s" % (SEALED, error))


def _ready_image(docker: Docker) -> str | None:
    """Make the image for office documents when it is not there and a person can see it being made: None, or why there
    is none."""
    image = image_name()
    if docker.image_id(image) is not None:
        return None
    if os.environ.get("NOTIFY_SOCKET"):
        return "the image for HWP and Word documents and PDF pages is not made yet: run `%s` once" % SETUP
    print("office      making the image %s (first time only, takes minutes)" % image, flush=True)
    return None if make_office_image(docker) is not None else IMAGE_FAILED % image


def _start_poppler(
    docker: Docker, image: str, image_id: str, state: Path, tools: Sequence[str], *, sealed: bool = False
) -> TexContainers:
    """Lead these Poppler commands to a container of the image that sees the state folder and changes nothing."""
    containers = TexContainers(docker, command_folder(state))
    name = container_name(state, "read")
    mounts = [Mount(TEX_IMAGE_DIR / "run.pl", RUNNER), Mount(TEX_IMAGE_DIR / "serve.pl", SERVER)]
    try:
        if (why := containers.start(name, image, docker.user(), [*mounts, *folder_mounts(state, False)])) is not None:
            raise OSError(why)
        for tool in tools:
            write_command(containers.commands, tool, docker.path, name, image_id, in_folder=False)
        drop_other_commands(containers.commands, tools)
        containers.lead(tools, name)
        containers.sealed = sealed
    except BaseException:
        containers.close()
        raise
    return containers
