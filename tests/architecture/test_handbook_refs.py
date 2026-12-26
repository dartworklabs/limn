"""The Handbook's cross-references stay true, and its topics state the present.

1. A section reference - `docs/handbook/X.md §Heading` in src/, tests/ and docs/, or `[X.md](X.md) §Heading` between
   Handbook files - names a heading of X.md. The text after the § runs on into the sentence, so a reference holds
   when it is the start of a heading, or a whole heading followed by other words or a Korean particle (§위치 추정에).
   `§N` names the numbered heading "N. ...". References chained with a comma (§A, §B) are checked too.
2. Every backticked `src/...` or `tests/...` path in a Handbook topic exists.
3. A name a topic gives in backticks - a camelCase, snake_case or CONSTANT_CASE identifier, a `STORE.member`, a CSS
   `--token` - stands somewhere in the sources, and a name it places in a file ("[`file`](link)의 `name`", "`name`
   (`file.ts`)" without the space) stands in that file. A rename that leaves the Handbook behind sends its reader to
   nothing. FOREIGN lists the names that are no part of Limn.
4. Relative links of every Markdown document lead to a file or folder that is there.
5. Topics carry no ISO dates (YYYY-MM-DD) outside code fences: history lives in git, CHANGELOG.md and the ADRs
   (docs/handbook/workflow.md §문서 동기화).
"""

import functools
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HANDBOOK = ROOT / "docs" / "handbook"
FILE_REF = re.compile(r"(?:docs/handbook/|\]\(\.\./handbook/)([a-z0-9-]+\.md)\)? §")
LINK_REF = re.compile(r"\]\(([a-z0-9-]+\.md)\) §")  # a link from one Handbook topic to another
CUT = re.compile(r"[:;,|\"']| - | — |\*/|-->|\. |\.$| and | or ")
PARTICLE = re.compile(r"(에서|에|으로|로|을|를|이|가|은|는|과|와|의|도)")
PATH = re.compile(r"`((?:src|tests)/[^`*<\s]+)`")
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
IDENTIFIER = re.compile(r"(_?[a-z][a-z0-9]*(?:_\w+|[A-Z]\w*)|[A-Z][A-Z0-9]*_[A-Z0-9_]+|[A-Z][a-z]+[A-Z]\w*)(?:\(\))?")
MEMBER = re.compile(r"([A-Z][A-Z0-9_]*)\.([a-z]\w*)(?:\(\))?")
TOKEN = re.compile(r"--[a-z][a-z0-9-]*")
SOURCE_SUFFIXES = {".py", ".ts", ".sh", ".css", ".html", ".mjs", ".js", ".json", ".toml", ".yml"}
# "[`path`](../../path)의 `a`·`b`": the names that follow are the file's.
OF_LINKED = re.compile(r"\]\(\.\./\.\./([^)#\s]+\.(?:py|ts|sh|mjs))\)의 (`[^`]+`(?:(?:·|, )`[^`]+`)*)")
OF_NAMED = re.compile(r"`(\w+)(?:\(\))?`\(`([\w/.-]+\.(?:py|ts|sh|mjs))`\)")
LINK = re.compile(r"\]\(([^)#\s:]+)(?:#[^)\s]*)?\)")
# Names the Handbook quotes from other programs, and the ones it makes up or says do not exist.
FOREIGN = {
    "BuildView", "META.pins_revv",  # examples of what there is not
    "noImplicitAny", "strictNullChecks", "strictPropertyInitialization", "useUnknownInCatchVariables",
    "noFallthroughCasesInSwitch", "noInlineConfig", "reportAny", "--writebaseline",  # tsc, ESLint, basedpyright
    "env_reset", "env_keep", "LD_PRELOAD", "OPENSSL_CONF",  # sudo and what it lets through
    "proxy_pass", "changeOrigin", "--single-branch",  # nginx, Vite, git
    "pNiceMatrix", "aNote", "linkStyle", "renderToString",  # LaTeX, a table's text, Mermaid, KaTeX
    "old_string", "too_slow", "patched_versions", "vulnerable_version_range",  # an editor, Hypothesis, GitHub
}  # fmt: skip
# Topics not yet brought to the present-tense rule; the documentation pass that cleans one removes it from this set.
DATES_PENDING: set[str] = set()


def prose_lines(path: Path) -> list[tuple[int, str]]:
    """The numbered lines of a Markdown file that lie outside ``` code fences."""
    out, fenced = [], False
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            out.append((n, line))
    return out


@functools.cache
def headings(name: str) -> tuple[str, ...]:
    """The heading texts of one Handbook topic, without the leading #s and backticks. Read once: hundreds of references
    name the same few topics."""
    lines = prose_lines(HANDBOOK / name)
    return tuple(t.lstrip("#").strip().replace("`", "") for _, t in lines if re.match(r"#{1,6} ", t))


def names_heading(text: str, heading: str) -> bool:
    """Whether the words after a § name this heading (see the module docstring for the forms that count)."""
    if heading.startswith(text) or text.startswith(heading):
        return True
    number = re.match(r"\d+(?!\d)", text)
    if number and heading.startswith(number.group() + "."):
        return True
    # Neither is a prefix of the other, so they differ somewhere: a heading word may end there and a particle begin.
    k = next(i for i, (a, b) in enumerate(zip(text, heading, strict=False)) if a != b)
    return k > 0 and heading[k] == " " and bool(PARTICLE.match(text[k:]))


def references(line: str, pattern: re.Pattern[str] = FILE_REF) -> list[tuple[str, str]]:
    """(topic, words after §) for every section reference on a line, including the §B of `X.md §A, §B`."""
    found = []
    for m in pattern.finditer(line):
        rest = line[m.end() - 1 :]
        following = pattern.search(rest, 1)
        pieces = (rest[: following.start()] if following else rest).split("§")[1:]
        for i, piece in enumerate(pieces):
            if i and not re.search(r"(,|·| and) ?$", pieces[i - 1]):
                break
            found.append((m.group(1), CUT.split(piece.replace("`", ""), maxsplit=1)[0].strip().rstrip(").")))
    return found


def tracked(*roots: str) -> list[Path]:
    """The text files git tracks under the given roots (the bundled vendor tree is not ours to check)."""
    listed = subprocess.run(["git", "ls-files", *roots], cwd=ROOT, capture_output=True, text=True, check=True)
    paths = [ROOT / p for p in listed.stdout.splitlines()]
    return [p for p in paths if p.is_file() and "vendor" not in p.parts and p.suffix not in {".png", ".pdf", ".otf"}]


def test_section_references_name_real_headings():
    """A reference whose heading was renamed or never existed fails with its file and line."""
    broken = []
    for path in tracked("src", "tests", "docs"):
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            refs = references(line) + (references(line, LINK_REF) if path.parent == HANDBOOK else [])
            for name, text in refs:
                where = f"{path.relative_to(ROOT)}:{n}"
                if not (HANDBOOK / name).is_file():
                    broken.append(f"{where}: no topic {name}")
                elif not any(names_heading(text, h) for h in headings(name) if text and h):
                    broken.append(f"{where}: {name} §{text}")
    assert broken == []


def test_backticked_repository_paths_exist():
    """A Handbook topic that names `src/...` or `tests/...` points at a file or folder that is there."""
    missing = [
        f"{topic.name}:{n}: {p}"
        for topic in sorted(HANDBOOK.glob("*.md"))
        for n, line in prose_lines(topic)
        for p in PATH.findall(line)
        if not (ROOT / p.rstrip("/")).exists()
    ]
    assert missing == []


@functools.cache
def sources() -> dict[str, str]:
    """The text of every source file git tracks, by its path; without this module, which names what does not exist."""
    named = {str(p.relative_to(ROOT)): p for p in tracked("src", "tools", "tests", ".github", "*.json", "*.toml")}
    return {
        name: path.read_text(encoding="utf-8", errors="replace")
        for name, path in named.items()
        if path.suffix in SOURCE_SUFFIXES and "dist" not in path.parts and path != Path(__file__).resolve()
    }


def test_backticked_names_stand_in_the_sources():
    """A topic names no function, constant, member or CSS token that the sources have no more."""
    text = "\n".join(sources().values())
    known = set(re.findall(r"\w+", text)) | set(TOKEN.findall(text)) | {Path(name).stem for name in sources()}
    known |= {
        f"{store}.{member}" for store, member in re.findall(r"\b([A-Z][A-Z0-9_]*)\??\.([a-z]\w*)", text)
    } | FOREIGN
    unknown = []
    for topic in sorted(HANDBOOK.glob("*.md")):
        for n, line in prose_lines(topic):
            for span in SPAN.findall(line):
                name = span.strip().removesuffix("()")
                shaped = IDENTIFIER.fullmatch(name) or TOKEN.fullmatch(name)
                member = MEMBER.fullmatch(name)
                if member and not (HANDBOOK / name).is_file() and member[2] in {"md", "json", "lock"}:
                    continue  # a file's name: SKILL.md
                if (shaped or member) and name not in known:
                    unknown.append(f"{topic.name}:{n}: {name}")
    assert unknown == []


def test_names_placed_in_a_file_stand_in_it():
    """Where a topic says which file holds a name, that file has it: a function that moved takes its sentence along."""
    placed = []
    for topic in sorted(HANDBOOK.glob("*.md")):
        for n, line in prose_lines(topic):
            placed += [
                (f"{topic.name}:{n}", path, name)
                for path, names in OF_LINKED.findall(line)
                for name in re.findall(r"`([A-Za-z_]\w*)(?:\(\))?`", names)
            ]
            placed += [(f"{topic.name}:{n}", path, name) for name, path in OF_NAMED.findall(line)]
    assert len(placed) > 100
    wrong = []
    for where, path, name in placed:
        texts = [text for file, text in sources().items() if file == path or file.endswith("/" + path)]
        if not any(re.search(rf"\b{name}\b", text) for text in texts):
            wrong.append(f"{where}: {name} in {path}")
    assert wrong == []


def test_relative_links_lead_somewhere():
    """A link of a document in this repository opens a file or folder. Decision records are left out: they are frozen."""
    frozen = (ROOT / "docs" / "adr", ROOT / "docs" / "superpowers")
    broken = [
        f"{path.relative_to(ROOT)}:{n}: {target}"
        for path in tracked("*.md")
        if not any(folder in path.parents for folder in frozen)
        for n, line in prose_lines(path)
        for target in LINK.findall(re.sub(r"`[^`]*`", "", line))
        if not (path.parent / target).exists()
    ]
    assert broken == []


def test_topics_carry_no_dates():
    """Dates belong to git, the CHANGELOG and the ADRs; a topic states the current rule without them."""
    dated = []
    for topic in sorted(HANDBOOK.glob("*.md")):
        if topic.name in DATES_PENDING:
            continue
        for n, line in prose_lines(topic):
            if DATE.search(line):
                dated.append(f"{topic.name}:{n}: {line.strip()[:80]}")
    assert dated == []


def test_pending_topics_still_need_the_pass():
    """A pending topic with no date left leaves DATES_PENDING, so the rule guards it from then on."""
    clean = [t for t in sorted(DATES_PENDING) if not any(DATE.search(s) for _, s in prose_lines(HANDBOOK / t))]
    assert clean == []
