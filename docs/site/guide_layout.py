"""Give the guide's plain Markdown its page layout, so the same text still reads well on GitHub.

The READMEs hold only headings, lists, tables and pictures. This extension recognises a few of those shapes and marks
them up for the site: the paths and the film on the home page, steps with a picture each, a picture beside the list
that follows it, the life of a pin, badges that look like the viewer's, symptoms that open to their fix, and one tab
per operating system.
"""

import json
import re
from html import escape
from pathlib import Path

from docutils import nodes
from sphinx.application import Sphinx
from sphinx.transforms import SphinxTransform
from sphinx.writers.html5 import HTML5Translator

PICTURES = "assets/walkthrough/"
FILM = "_static/film/"

# The badge table's first column, painted as the viewer paints each badge. A name not listed keeps the neutral badge.
BADGES = {
    "question": ("질문", "Question"),
    "claimed": ("처리 중", "In progress"),
    "review": ("Alice님 확인 필요", "Needs Alice's review"),
    "warn": (
        *("다시 열림", "위치 잃음", "위치 불확실", "과거 위치"),
        *("Reopened", "Location lost", "Location uncertain", "Past location"),
    ),
}
STATES = ("open", "claimed", "review", "done")
# Sections of the installation page that a reader needs only one of.
SYSTEMS = ("macOS", "Debian이나 Ubuntu", "Debian or Ubuntu")


class tagged(nodes.General, nodes.Element):  # noqa: N801 - docutils names nodes in lower case
    """An HTML element docutils has no node for; its name is in ``tag``."""


def visit_tagged(self: HTML5Translator, node: tagged) -> None:
    """Open the element."""
    self.body.append(self.starttag(node, node["tag"], ""))


def depart_tagged(self: HTML5Translator, node: tagged) -> None:
    """Close the element."""
    self.body.append(f"</{node['tag']}>\n")


def element(tag: str, *children: nodes.Node, classes: tuple[str, ...] = ()) -> tagged:
    """Build a tagged element holding children."""
    node = tagged("", *children, tag=tag)
    node["classes"] = list(classes)
    return node


def rows(table: nodes.table) -> list[list[nodes.entry]]:
    """List a table's body rows as their cells."""
    body = next(iter(table.findall(nodes.tbody)))
    return [[cell for cell in row.children if isinstance(cell, nodes.entry)] for row in body.findall(nodes.row)]


def text_of(cell: nodes.entry) -> list[nodes.Node]:
    """Take a cell's text with its links and code, without the paragraph around it."""
    return [child for block in cell.children for child in block.children]


class GuideLayout(SphinxTransform):
    """Mark the shapes this guide uses with the elements and classes its stylesheet lays out."""

    default_priority = 400

    def apply(self, **_kwargs: object) -> None:
        """Lay out one page."""
        if self.env.docname == self.config.root_doc:
            self.film()
            next(iter(self.document.findall(nodes.bullet_list)))["classes"].append("paths")
        for table in list(self.document.findall(nodes.table)):
            head = next(iter(table.findall(nodes.entry))).astext()
            if head in ("증상", "What you see"):
                self.symptoms(table)
            elif head in ("상태", "State"):
                self.life(table)
            elif head in ("배지", "Badge"):
                self.badges(table)
            elif head in ("키", "Key"):
                table["classes"].append("keys")
        for listing in list(self.document.findall(nodes.enumerated_list)):
            before = listing.parent[listing.parent.index(listing) - 1]
            if isinstance(before, nodes.image):
                self.beside(before, listing)
            elif all(any(True for _ in item.findall(nodes.image)) for item in listing.children):
                listing["classes"].append("steps")
        self.choice()
        self.pictures()

    def beside(self, image: nodes.image, listing: nodes.enumerated_list) -> None:
        """Set a picture next to the list that explains it, so both stay in sight."""
        kind = "beside"
        if "/viewer." in image["uri"]:
            # The list names the numbered regions of the picture, so its numbers look like the ones drawn there.
            kind = "beside-viewer"
            listing["classes"].append("regions")
            for item in listing.children:
                name = next(iter(item.findall(nodes.strong)))
                name[0] = nodes.Text(name.astext().rstrip("."))
        parent, at = listing.parent, listing.parent.index(listing)
        parent.remove(listing)
        parent.remove(image)
        parent.insert(at - 1, element("div", image, listing, classes=(kind,)))

    def choice(self) -> None:
        """Group the sections for each operating system, which the page's script turns into tabs."""
        systems = [s for s in self.document.findall(nodes.section) if s[0].astext() in SYSTEMS]
        if systems:
            parent, at = systems[0].parent, systems[0].parent.index(systems[0])
            for system in systems:
                parent.remove(system)
            parent.insert(at, element("div", *systems, classes=("choice",)))

    def pictures(self) -> None:
        """Pair each screenshot with the one of the dark theme."""
        for image in list(self.document.findall(nodes.image)):
            # The root README sits one folder up from the guide, whose layout the built source keeps.
            image["uri"] = image["uri"].removeprefix("docs/")
            if not image["uri"].startswith(PICTURES):
                continue
            image["classes"].append("shot")
            if "/viewer." not in image["uri"]:
                # Only the numbered screen is worth opening larger; the others are shown at their own size.
                image["classes"].append("no-scaled-link")
            stem, _, tail = image["uri"].partition(".")
            dark = f"{stem}.dark.{tail}"
            if (Path(self.env.srcdir) / dark).exists():
                twin = image.deepcopy()
                twin["uri"] = dark
                twin["classes"].append("dark-only")
                image["classes"].append("light-only")
                image.parent.insert(image.parent.index(image) + 1, twin)

    def film(self) -> None:
        """Replace the home page's moving picture with a film, keeping the list under it as the film's captions."""
        picture = next(raw for raw in self.document.findall(nodes.raw) if "/scene." in raw.astext())
        section = picture.parent
        steps = section[section.index(picture) + 1]
        label = re.search(r'alt="([^"]*)"', picture.astext())[1]
        language = self.config.language
        # When each caption's part of the film starts, and the film's length, for the wide and the phone cut.
        times = json.loads((Path(self.app.confdir) / "film.json").read_text("utf-8"))[language]
        video = nodes.raw(
            "",
            f'<video muted playsinline controls preload="none" width="1600" height="960" aria-label="{label}"'
            f' poster="{FILM}film-desk.{language}.light.jpg" data-film="{FILM}" data-language="{language}"'
            f' data-times="{escape(json.dumps(times))}">'
            f'<source src="{FILM}film-desk.{language}.light.mp4" type="video/mp4"></video>',
            format="html",
        )
        section.remove(steps)
        steps["classes"].append("film-steps")
        section.replace(
            picture, element("div", element("div", video, classes=("film-stage",)), steps, classes=("film",))
        )

    def symptoms(self, table: nodes.table) -> None:
        """Show every symptom as a line that opens to its fix."""
        entries = [
            element("details", element("summary", *text_of(symptom)), nodes.paragraph("", "", *text_of(fix)))
            for symptom, fix in rows(table)
        ]
        table.replace_self(element("div", *entries, classes=("symptoms",)))

    def life(self, table: nodes.table) -> None:
        """Draw the states of a pin as stations on one line, in the viewer's colours."""
        stations = []
        for state, (name, meaning, action) in zip(STATES, rows(table), strict=True):
            badge = element("span", nodes.Text(name.astext()), classes=("state", f"state-{state}"))
            stations.append(
                element(
                    "li",
                    nodes.paragraph("", "", badge),
                    nodes.paragraph("", "", *text_of(meaning)),
                    nodes.paragraph("", "", *text_of(action), classes=["life-do"]),
                    classes=(f"life-{state}",),
                )
            )
        table.replace_self(element("ol", *stations, classes=("life",)))

    def badges(self, table: nodes.table) -> None:
        """Paint the first column as the badges the viewer shows."""
        table["classes"].append("badges")
        kinds = {name: kind for kind, names in BADGES.items() for name in names}
        for name, _meaning in rows(table):
            for strong in list(name.findall(nodes.strong)):
                text = strong.astext()
                strong.replace_self(
                    element("span", nodes.Text(text), classes=("badge", f"badge-{kinds.get(text, 'plain')}"))
                )


def setup(app: Sphinx) -> dict[str, bool]:
    """Register the layout and its element."""
    app.add_node(tagged, html=(visit_tagged, depart_tagged))
    app.add_transform(GuideLayout)
    return {"parallel_read_safe": True}
