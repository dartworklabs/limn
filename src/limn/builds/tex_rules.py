"""Where a run's LaTeX tools come from: this machine or a container (docs/handbook/build-sync.md §컨테이너의 TeX)."""

from dataclasses import dataclass
from typing import Literal, TypeAlias

# --tex: auto takes the container only on a machine without latexmk; host never does; docker always does.
TexMode: TypeAlias = Literal["auto", "host", "docker"]


@dataclass(frozen=True)
class Machine:
    """What the choice depends on, as found at startup.

    latex_served: a served document is built with LaTeX. latexmk_found: latexmk is on PATH. docker_answers: the docker
    command is there and its daemon replies. image_present: the image to use is on this machine already. managed: a
    service manager started the server, so nobody watches a long image build and a start check would give up on it.
    """

    latex_served: bool
    latexmk_found: bool
    docker_answers: bool
    image_present: bool
    managed: bool


@dataclass(frozen=True)
class HostTools:
    """Use what PATH gives, as without this feature."""


@dataclass(frozen=True)
class ContainerTools:
    """Run the LaTeX tools in containers, making the image first when it is not there."""


@dataclass(frozen=True)
class NoTools:
    """Neither latexmk nor Docker is here: serve without them and say what to install."""


@dataclass(frozen=True)
class ImageNotMade:
    """A managed start without the image: serve without the tools and say how to make it."""


@dataclass(frozen=True)
class DockerNeeded:
    """--tex docker without a Docker that answers: refuse to start."""


TexChoice: TypeAlias = HostTools | ContainerTools | NoTools | ImageNotMade | DockerNeeded


def choose_tools(mode: TexMode, machine: Machine) -> TexChoice:
    """The choice for one run. A run without a LaTeX document never touches Docker, whatever the mode."""
    if mode == "host" or not machine.latex_served:
        return HostTools()
    if mode == "docker":
        return ContainerTools() if machine.docker_answers else DockerNeeded()
    if machine.latexmk_found:
        return HostTools()
    if not machine.docker_answers:
        return NoTools()
    if machine.managed and not machine.image_present:
        return ImageNotMade()
    return ContainerTools()
