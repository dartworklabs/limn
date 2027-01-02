"""The guide that goes with the tools of a home: one Markdown file, which is also an agent skill."""

import hashlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

_FILE = Path(__file__).parent / "guide" / "SKILL.md"
_URI = "skill://pins/SKILL.md"
_MARK = "---\n"


@dataclass(frozen=True)
class Guide:
    """The file, where a client reads it as a skill, and its front matter."""

    uri: str
    name: str
    description: str
    whole: str
    text: str  # without the front matter

    def entry(self) -> dict[str, object]:
        """The skill as `skills/list` names it
        (https://skills.extensions.modelcontextprotocol.io/specification/beta/skills)."""
        raw = self.whole.encode()
        file = {"uri": self.uri, "digest": "sha256:" + hashlib.sha256(raw).hexdigest(), "size": len(raw)}
        return {
            "uri": self.uri,
            "frontmatter": {"name": self.name, "description": self.description},
            "resources": [file],
        }


@cache
def read_guide() -> Guide:
    """The packaged guide. ValueError when its front matter is not the two lines this reads."""
    whole = _FILE.read_text(encoding="utf-8")
    _, head, text = whole.split(_MARK, 2)
    fields = dict(line.split(": ", 1) for line in head.splitlines())
    description = fields["description"].removeprefix('"').removesuffix('"').replace('\\"', '"')
    return Guide(_URI, fields["name"], description, whole, text.strip() + "\n")
