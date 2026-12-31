# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "sphinx==9.1.1",
#     "markdown-it-py==4.4.0",
#     "myst-parser==5.2.1",
#     "shibuya==2026.7.12",
# ]
# ///
"""Build the Limn site in both languages: the landing page, and the user guide from the GitHub READMEs."""

import json
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote

from markdown_it import MarkdownIt
from myst_parser.slugs import github_slugify

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "docs/site"
OUTPUT = ROOT / "build/docs"
GITHUB = "https://github.com/dartworklabs/limn"
PAGES = "https://dartworklabs.github.io/limn/"
# The guide's own first page. The landing page takes index.html.
GUIDE_HOME = "guide"

# Each page is one level-two section. The filenames are also the translation keys for the language switch.
# GUIDE sections come from docs/README*.md, whose remaining sections form the home page; README sections from
# the root README*.md.
GUIDE = {
    "en": {
        "first-pin": "Your first pin",
        "review": "Review and discuss",
        "viewer": "The viewer at a glance",
        "try": "Try Limn without TeX",
        "help": "Troubleshooting",
    },
    "ko": {
        "first-pin": "첫 핀 남기기",
        "review": "검토하고 대화하기",
        "viewer": "화면 한눈에 보기",
        "try": "TeX 없이 시작하기",
        "help": "문제 해결",
    },
}
README = {
    "en": {
        "install": "Install",
        "start": "Run one server",
        "files": "Review other documents",
        "share": "Share a manuscript",
        "running": "Keep a server running",
        "agent": "Work with an agent",
    },
    "ko": {
        "install": "설치",
        "start": "서버 하나 띄우기",
        "files": "다른 문서도 함께 열기",
        "share": "공저자와 원고 공유하기",
        "running": "서버 계속 실행하기",
        "agent": "에이전트에게 수정 맡기기",
    },
}
HOME = {"en": "More help", "ko": "더 알아보기"}
SWITCH = {"en": "English · [한국어](README.ko.md)", "ko": "[English](README.md) · 한국어"}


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


def code_spans(text: str) -> Iterator[tuple[int, int]]:
    """Yield where each inline code span starts and ends. As in CommonMark, an escaped backtick opens none, a span
    closes at the next run of as many backticks, and a run that never closes is plain text."""
    i = 0
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == "`":
            run = len(text) - i - len(text[i:].lstrip("`"))
            if close := re.compile(rf"(?<!`)`{{{run}}}(?!`)").search(text, i + run):
                yield i, close.end()
                i = close.end()
            else:
                i += run
        else:
            i += 1


def rewrite_outside_code(text: str, url: str, dest: str) -> tuple[str, int]:
    """Point every ](url) link destination outside inline code at dest, keeping any title, and count them."""
    destination = re.compile(rf"\]\({re.escape(url)}(?=[)\s])")
    parts: list[str] = []
    count = last = 0
    for start, end in [*code_spans(text), (len(text), len(text))]:
        rewritten, found = destination.subn(lambda _: f"]({dest}", text[last:start])
        parts += [rewritten, text[start:end]]
        count += found
        last = end
    return "".join(parts), count


def page_source(body: str, origin: Path, page: str, routes: dict[tuple[Path, str], str]) -> str:
    """Promote extracted headings and route inline Markdown links without editing code examples."""
    lines = body.splitlines(keepends=True)
    # Table cells share their row's line range, so links are counted per range, not per inline token.
    rewrites: dict[tuple[int, int], dict[str, tuple[str, int]]] = {}
    for token in MarkdownIt().parse(body):
        if not token.map:
            continue
        start, end = token.map
        if token.type == "heading_open" and not token.level and page != GUIDE_HOME:
            lines[start] = lines[start].removeprefix("#")
        if token.type != "inline":
            continue
        links = rewrites.setdefault((start, end), {})
        for child in token.children or []:
            if child.type != "link_open":
                continue
            url = unquote(str(child.attrGet("href")))
            if url.startswith(("https://", "http://")):
                continue
            path, _, fragment = url.partition("#")
            target = (origin.parent / path).resolve() if path else origin
            if local := routes.get((target, fragment)):
                # Within the same page MyST resolves the bare anchor.
                dest = local.removeprefix(f"{page}.md") if local.startswith(f"{page}.md#") else local
            elif not path:
                continue  # MyST checks links within the page.
            elif target.parent == ROOT / "docs" and target.name == origin.name:
                dest = f"{GUIDE_HOME}.md" + (f"#{fragment}" if fragment else "")
            else:
                dest = repository_link(target, fragment)
            links[url] = (dest, links.get(url, ("", 0))[1] + 1)
    for (start, end), links in rewrites.items():
        # Rewriting the range at once keeps its line count, so the other ranges still hold.
        block = "".join(lines[start:end])
        for url, (dest, links_found) in links.items():
            block, count = rewrite_outside_code(block, url, dest)
            if count != links_found:
                # Angle brackets or percent-encoding would leave the GitHub link in place.
                raise ValueError(f"Cannot rewrite every link to {url} in {origin}: write each as ]({url})")
        lines[start:end] = block.splitlines(keepends=True)
    return "".join(lines)


def write_sources(source: Path, language: str) -> None:
    """Stage one language's pages and screenshots, failing on missing sections or files."""
    name = "README.ko.md" if language == "ko" else "README.md"
    readme = ROOT / name
    guide = ROOT / "docs" / name
    home = HOME[language]

    root_sections = sections(readme, set(README[language].values()))
    guide_sections = sections(guide, set(GUIDE[language].values()) | {home})
    pages = {page: root_sections[title] for page, title in README[language].items()}
    origins = dict.fromkeys(pages, readme)
    for page, title in GUIDE[language].items():
        pages[page] = guide_sections.pop(title)
        origins[page] = guide
    # A new section must be given a page, not appended to the home page unnoticed.
    if extra := guide_sections.keys() - {"", home}:
        raise ValueError(f"Sections without a page in {guide}: {', '.join(sorted(extra))}")
    # The header links each page to its translation instead of the GitHub guide.
    if guide_sections[""].count(SWITCH[language]) != 1:
        raise ValueError(f"Expected a single language switch in {guide}")
    pages[GUIDE_HOME] = "".join(guide_sections.values()).replace(SWITCH[language], "", 1)
    origins[GUIDE_HOME] = guide

    # A link to a heading goes to the page that now holds it: a page's first heading names the page itself.
    routes: dict[tuple[Path, str], str] = {}
    for page, body in pages.items():
        tokens = MarkdownIt().parse(body)
        slugs = [github_slugify(tokens[i + 1].content) for i, t in enumerate(tokens) if t.type == "heading_open"]
        for i, slug in enumerate(slugs):
            # GitHub numbers a repeated anchor and MyST may not, so a link to one could land on either heading.
            if (origins[page], slug) in routes:
                raise ValueError(f"Repeated heading anchor in {origins[page]}: #{slug}")
            routes[origins[page], slug] = f"{page}.md" if i == 0 and page != GUIDE_HOME else f"{page}.md#{slug}"

    # Keep GitHub's relative image paths intact in the temporary MyST source tree.
    screenshots = Path("assets/walkthrough")
    (source / screenshots).mkdir(parents=True)
    for image in sorted((guide.parent / screenshots).glob(f"*.{language}.png")):
        shutil.copyfile(image, source / screenshots / image.name)

    for page, body in pages.items():
        text = page_source(body, origins[page], page, routes)
        if page == GUIDE_HOME:
            text += (SITE / f"navigation.{language}.md").read_text(encoding="utf-8")
        (source / f"{page}.md").write_text(text, encoding="utf-8")


def write_landing(language: str, output: Path) -> None:
    """Fill the landing page with one language's copy and the install command of its README."""
    home = SITE / "landing"
    copy: dict[str, str] = json.loads((home / f"copy.{language}.json").read_text(encoding="utf-8"))
    readme = ROOT / ("README.ko.md" if language == "ko" else "README.md")
    install = re.search(r"^uv tool install git\+https://\S+$", readme.read_text(encoding="utf-8"), re.MULTILINE)
    if not install:
        raise ValueError(f"No install command in {readme}")
    values = copy | {
        "language": language,
        "root": "../" if language == "ko" else "",
        "other_href": "../index.html" if language == "ko" else "ko/index.html",
        "home": PAGES,
        "address": f"{PAGES}ko/" if language == "ko" else PAGES,
        "install": install[0],
    }
    page = (home / "page.html").read_text(encoding="utf-8")
    slots = set(re.findall(r"\{\{(\w+)\}\}", page))
    if slots != values.keys():
        raise ValueError(f"Landing copy ({language}) and page differ: {', '.join(sorted(slots ^ values.keys()))}")
    filled = re.sub(r"\{\{(\w+)\}\}", lambda slot: escape(values[slot[1]]), page)
    (output / "index.html").write_text(filled, encoding="utf-8")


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
        write_landing(language, output)
    # The landing page reads the viewer's own copy of Pretendard. The browser fetches only the slices its text needs.
    shutil.copytree(ROOT / "src/limn/vendor/pretendard", OUTPUT / "_static/pretendard", dirs_exist_ok=True)


if __name__ == "__main__":
    main()
