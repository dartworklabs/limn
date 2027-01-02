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
    Lacking,
    Machine,
    NoTools,
    TexMode,
    TexOutput,
    choose_tools,
    first_lacking,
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


@pytest.mark.parametrize(
    ("printed", "lacking"),
    [
        ("! LaTeX Error: File `newtxtext.sty' not found.\n\nType X to quit", "newtxtext.sty"),
        ("(./main.tex\n! LaTeX Error: File `sn-jnl.cls' not found.", "sn-jnl.cls"),
        (
            "! Package babel Error: Unknown option 'ngerman'. Either you misspelled it\n"
            "(babel)                or the language definition file ngerman.ldf\n(babel)                was not found.",
            "ngerman.ldf",
        ),
        ("/tmp/copy/main.tex:2: LaTeX Error: File `ulem.sty' not found.", "ulem.sty"),
        ("I couldn't open style file apsrmp4-9.bst\n---line 3 of file main.aux", "apsrmp4-9.bst"),
        (
            '! Package fontspec Error: \n(fontspec)                The font "Malgun Gothic" cannot be found; this may',
            "Malgun Gothic",
        ),
    ],
)
def test_a_missing_package_or_font_is_known_by_name(printed, lacking):
    """The words are those of the tools in Limn's image: the name is what the person has to look for."""
    assert first_lacking(TexOutput("This is pdfTeX\n%s\n! Emergency stop." % printed)) == Lacking(lacking)


@pytest.mark.parametrize(
    "printed",
    [
        "! Undefined control sequence.",
        "! LaTeX Error: File `chapters/two.tex' not found.",
        "./main.tex:4: LaTeX Error: File `chapters/two.tex' not found.",
        "l.3 File `x.sty' not found",
    ],
)
def test_an_error_of_the_manuscript_itself_gets_no_word_about_the_image(printed):
    """No image has the author's own chapter: the advice would send them the wrong way."""
    assert first_lacking(TexOutput(printed)) is None
