# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "sphinx==9.1.1",
#     "markdown-it-py==4.4.0",
#     "myst-parser==5.2.1",
#     "shibuya==2026.7.12",
# ]
# ///
"""Build both languages of the Limn user guide from the GitHub READMEs."""

import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote

from markdown_it import MarkdownIt
from myst_parser.slugs import github_slugify

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "docs/site"
OUTPUT = ROOT / "build/docs"
GITHUB = "https://github.com/dartworklabs/limn"

# The filenames are also the translation keys for the language switch.
TOPICS = {
    "en": {
        "install": "Install",
        "start": "Run one server",
        "files": "Review other documents",
        "share": "Share a manuscript",
        "agent": "For agents",
    },
    "ko": {
        "install": "설치",
        "start": "서버 하나 띄우기",
        "files": "다른 문서도 함께 열기",
        "share": "공저자와 원고 공유하기",
        "agent": "에이전트에게 수정 맡기기",
    },
}


def sections(path: Path, required: set[str]) -> dict[str, str]:
    """Split at level-two headings, rejecting missing or duplicate sections before rendering."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    tokens = MarkdownIt().parse(text)
    starts = {"": 0}
    for i, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag == "h2" and not token.level and token.map:
            title = tokens[i + 1].content
            if title in starts:
                raise ValueError(f"Duplicate section in {path}: {title}")
            starts[title] = token.map[0]
    if missing := required - starts.keys():
        raise ValueError(f"Missing sections in {path}: {', '.join(sorted(missing))}")
    ends = [*starts.values(), len(lines)][1:]
    return {title: "".join(lines[start:end]) for (title, start), end in zip(starts.items(), ends, strict=True)}


def repository_link(path: Path, fragment: str) -> str:
    """Link non-guide material on GitHub only if this checkout has the target."""
    relative = path.relative_to(ROOT)
    if not path.exists():
        raise ValueError(f"Missing link target: {relative}")
    if fragment:
        tokens = MarkdownIt().parse(path.read_text(encoding="utf-8"))
        headings = (tokens[i + 1].content for i, token in enumerate(tokens) if token.type == "heading_open")
        if fragment not in map(github_slugify, headings):
            raise ValueError(f"Missing link target: {relative}#{fragment}")
    kind = "tree" if path.is_dir() else "blob"
    return f"{GITHUB}/{kind}/main/{relative}" + (f"#{fragment}" if fragment else "")


def page_source(body: str, origin: Path, page: str, routes: dict[tuple[Path, str], str]) -> str:
    """Promote extracted headings and route inline Markdown links without editing code examples."""
    lines = body.splitlines(keepends=True)
    for token in MarkdownIt().parse(body):
        if not token.map:
            continue
        start, end = token.map
        if token.type == "heading_open" and not token.level and page != "index":
            lines[start] = lines[start].removeprefix("#")
        if token.type != "inline":
            continue
        for child in token.children or []:
            if child.type != "link_open":
                continue
            url = unquote(str(child.attrGet("href")))
            if url.startswith(("https://", "http://")):
                continue
            path, _, fragment = url.partition("#")
            target = (origin.parent / path).resolve() if path else origin
            if local := routes.get((target, fragment)):
                dest = f"{local}.md"
            elif not path:
                continue  # MyST checks links within the page.
            elif target.parent == ROOT / "docs" and target.name == origin.name:
                dest = "index.md" + (f"#{fragment}" if fragment else "")
            else:
                dest = repository_link(target, fragment)
            for i in range(start, end):
                lines[i] = lines[i].replace(f"]({url})", f"]({dest})")
    return "".join(lines)


def write_sources(source: Path, language: str) -> None:
    """Stage one language's pages and screenshots, failing on missing sections or files."""
    name = "README.ko.md" if language == "ko" else "README.md"
    readme = ROOT / name
    guide = ROOT / "docs" / name
    topics = TOPICS[language]
    if language == "ko":
        help_title = "문제 해결"
        switch = "[English](README.md) · 한국어"
        required = {"첫 핀 남기기", "TeX 없이 시작하기", "더 알아보기"}
    else:
        help_title = "Troubleshooting"
        switch = "English · [한국어](README.ko.md)"
        required = {"Your first pin", "Try Limn without TeX", "More help"}

    routes = {(readme, github_slugify(title)): page for page, title in topics.items()}
    routes[guide, github_slugify(help_title)] = "help"
    root_sections = sections(readme, set(topics.values()))
    guide_sections = sections(guide, required | {help_title})
    pages = {page: root_sections[title] for page, title in topics.items()}
    pages["help"] = guide_sections.pop(help_title)
    # The header links each page to its translation instead of the GitHub guide.
    if guide_sections[""].count(switch) != 1:
        raise ValueError(f"Expected a single language switch in {guide}")
    pages["index"] = "".join(guide_sections.values()).replace(switch, "", 1)

    # Keep GitHub's relative image paths intact in the temporary MyST source tree.
    screenshots = Path("assets/walkthrough")
    (source / screenshots).mkdir(parents=True)
    for view in ("overview", "pdf", "step-1", "step-2", "step-3", "step-4"):
        image = screenshots / f"{view}.{language}.png"
        shutil.copyfile(guide.parent / image, source / image)

    for page, body in pages.items():
        origin = readme if page in topics else guide
        text = page_source(body, origin, page, routes)
        if page == "index":
            text += (SITE / f"navigation.{language}.md").read_text(encoding="utf-8")
        (source / f"{page}.md").write_text(text, encoding="utf-8")


def main() -> None:
    """Invoke Sphinx separately per language with fresh sources and fatal warnings."""
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for language, output in (("en", OUTPUT), ("ko", OUTPUT / "ko")):
        with TemporaryDirectory(dir=OUTPUT.parent) as work:
            source = Path(work) / "source"
            source.mkdir()
            write_sources(source, language)
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "sphinx",
                    "-W",
                    "-n",
                    "-b",
                    "html",
                    "-c",
                    SITE,
                    "-D",
                    f"language={language}",
                    "-d",
                    Path(work) / "cache",
                    source,
                    output,
                ],
                check=True,
            )


if __name__ == "__main__":
    main()
