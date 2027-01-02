"""Where the tools that draw HWP and Word documents come from (docs/handbook/build-sync.md §HWP·Word 문서)."""

from dataclasses import dataclass
from typing import TypeAlias


@dataclass(frozen=True)
class OfficeMachine:
    """What the choice depends on, as found when a document is drawn.

    tools_found: every tool the document's kind needs is on PATH. docker_answers: the docker command is there and its
    daemon replies. image_present: Limn's image is on this machine.
    """

    tools_found: bool
    docker_answers: bool
    image_present: bool


@dataclass(frozen=True)
class UseHost:
    """Run the tools on PATH."""


@dataclass(frozen=True)
class UseContainer:
    """Run the tools in a container of Limn's image."""


@dataclass(frozen=True)
class MakeImage:
    """Docker answers and the image is not made yet."""


@dataclass(frozen=True)
class NeedDocker:
    """There are neither tools nor a Docker that answers."""


OfficeChoice: TypeAlias = UseHost | UseContainer | MakeImage | NeedDocker


def choose_office_tools(machine: OfficeMachine) -> OfficeChoice:
    """The choice for one document."""
    if machine.tools_found:
        return UseHost()
    if not machine.docker_answers:
        return NeedDocker()
    return UseContainer() if machine.image_present else MakeImage()
