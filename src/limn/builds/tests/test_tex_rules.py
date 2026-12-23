"""limn.builds.tex_rules - when a run takes its LaTeX tools from a container.

Run: uv run pytest -q src/limn/builds/tests/test_tex_rules.py
"""

import itertools

import pytest

from limn.builds.tex_rules import (
    ContainerTools,
    DockerNeeded,
    HostTools,
    ImageNotMade,
    Machine,
    NoTools,
    TexMode,
    choose_tools,
)

BARE = Machine(latex_served=True, latexmk_found=False, docker_answers=True, image_present=True, managed=False)
MODES: tuple[TexMode, ...] = ("auto", "host", "docker")


@pytest.mark.parametrize(
    ("mode", "latexmk", "docker", "image", "managed", "expected"),
    [
        ("auto", True, True, True, False, HostTools()),  # an installed TeX is never replaced unasked
        ("auto", False, True, True, False, ContainerTools()),
        ("auto", False, True, False, False, ContainerTools()),  # a person watches the image being made
        ("auto", False, True, False, True, ImageNotMade()),  # a service must not hang on a download
        ("auto", False, True, True, True, ContainerTools()),
        ("auto", False, False, False, False, NoTools()),
        ("host", False, True, True, False, HostTools()),
        ("docker", True, True, True, False, ContainerTools()),
        ("docker", False, True, False, True, ContainerTools()),  # asked for by name, so a service waits too
        ("docker", True, False, False, False, DockerNeeded()),
    ],
)
def test_the_choice_for_a_latex_run(mode, latexmk, docker, image, managed, expected):
    """Each mode's answer for the machine described."""
    machine = Machine(True, latexmk, docker, image, managed)
    assert choose_tools(mode, machine) == expected


def test_a_run_without_latex_never_takes_a_container():
    """Markdown, Typst and PDF runs start the same whatever Docker is and whatever --tex says."""
    for mode, latexmk, docker, image, managed in itertools.product(MODES, *[(False, True)] * 4):
        assert choose_tools(mode, Machine(False, latexmk, docker, image, managed)) == HostTools()
