# Contributing

Thanks for helping with Limn.

## Setup

```bash
uv sync --group dev
uv run playwright install chromium        # browser layout tests; skipped if no Chromium is found
uv run pytest -q -rs    # Python tests (server, CLI, migrate, naming)
bash src/limn/administration/tests/test_instances.sh              # instance manager (stubs systemd/tailscale; touches nothing)
uv run ruff check                         # lint (the rules in pyproject.toml)
uv run ruff format --check                # formatting; `uv run ruff format` applies it
uv run shellcheck src/limn/administration/instances.sh src/limn/administration/instance_*.sh src/limn/administration/tests/*.sh src/limn/builds/office_image/make.sh
uv run python tools/check_boundaries.py    # public feature exports and import graph
uv run python tools/check_fitness.py      # module roles from file names; per-slice baseline may only go down
uv run python tools/check_types.py        # basedpyright as Linux and macOS; no error is allowed
npm ci --ignore-scripts && npm run typecheck   # type check of the viewer's TypeScript modules (tsconfig.json; dev only, Node 22)
npm run build                             # after changing src/limn/viewer/js: rebuild src/limn/viewer/dist/viewer.js and commit it
npm run build:check                       # the committed built script is what the modules build (CI runs this)
npm run format:check                      # Prettier (.prettierrc.json) over the viewer modules and the repo's .mjs tools; `npm run format` applies it
npm test                                  # the viewer checks' own cases (tools/tests)
uv run python tools/strict_ratchet.py     # strict tsc, ESLint and module-boundary counts per viewer module may only go down
git config blame.ignoreRevsFile .git-blame-ignore-revs   # once: git blame skips the whole-tree reformats and the TypeScript conversion
```

The server is stdlib-only Python 3.10+ (the modules in `src/limn/`, wired together by `src/limn/server.py`);
the viewer is static files in `src/limn/viewer/` plus one script built from its ES modules, written in TypeScript
(`src/limn/viewer/js/**/*.ts`, erasable syntax only: the build takes the types out), and committed
(`src/limn/viewer/dist/viewer.js`, docs/adr/0042-viewer-es-modules.md, docs/adr/0043-viewer-typescript.md), so
installing and serving need no Node. The Python tests that read a module's code read it without its types, so they need
`npm ci --ignore-scripts` too; without it they skip. Please
keep the runtime dependency-free and the viewer free of UI frameworks. Rendering needs a TeX distribution with SyncTeX (`latexmk`/`pdflatex`) and Poppler
(`pdftoppm`) at runtime, but the tests do not.

## User guides

Edit [the English guide](docs/README.md), [the Korean guide](docs/README.ko.md) and the corresponding
sections of the two root READMEs. From the repository root, run `uv run --locked tools/build_docs.py`.
Open `build/docs/index.html` (English) or `build/docs/ko/index.html` (Korean) directly in a browser.
These are the landing pages, made from [`docs/site/landing/`](docs/site/landing/page.html); the guide starts at
`guide.html` beside each.

The script uses Python 3.12 or newer and its own lockfile for Sphinx, MyST Parser and the Shibuya theme.
After building, run `uv run --locked pytest -q -n 0 docs/site/test_search.py` with Chromium installed
as in [Setup](#setup). On pull requests and pushes to `main`, CI checks the build, the localized pictures in both
themes, every page at eight screen sizes, the film, tabs and copy buttons, offline search and language switch.
The System Handbook has a separate Pandoc build.

Keep the sources to plain headings, lists, tables and pictures, so they also read well on GitHub.
[`docs/site/guide_layout.py`](docs/site/guide_layout.py) recognises a few of those shapes and lays them out on the
site ([the list](docs/handbook/verification.md#사용-안내서-html-빌드)). Keep both languages in the same order and
shape. [`docs/assets/README.md`](docs/assets/README.md) describes the pictures and how they are made.

On each push to `main`, [Publish user guide](.github/workflows/pages.yml) builds both languages and
publishes only `build/docs` to GitHub Pages ([English](https://dartworklabs.github.io/limn/),
[Korean](https://dartworklabs.github.io/limn/ko/)). To redeploy, run that workflow on `main`
from the Actions tab. The repository's Pages source must be set to **GitHub Actions**.

## Design documentation

The System Handbook in [docs/handbook/](docs/handbook/index.md) (Korean) is where the design lives:
purpose and sources of truth, architecture and invariants, the pin domain, the viewer, build and sync,
the HTTP API contract, operations, verification gates, the change workflow, and our coding rules.
The chapters hold the current rules and their reasons; [docs/adr/](docs/adr/index.md) keeps the history and sources of decisions.
Read the chapters that touch your change before you start, and update them in the same pull request
when the current behaviour changes. The chapters state the current behaviour in the present tense;
dates, before/after numbers and progress notes go in the pull request or the CHANGELOG.

## Conventions

- Code, comments, docstrings, test names, commit messages, CLI help and log messages are in
  **English**. The Handbook is Korean. The agent skill (`skills/limn/`) is English only.
  `README.md`/`README.ko.md` are a pair; keep both in sync when you change one.
- Coding rules come from our coding skills (`code-implement`, `code-testing`, `code-security`) and take
  precedence over conventions found in the existing code. Their Limn boundaries and verification coverage
  are in [docs/handbook/code-style-roadmap.md](docs/handbook/code-style-roadmap.md).
- UI strings go through the viewer's message table (Korean and English, `src/limn/viewer/ui_en.json`). The Korean
  text in the template is the key. Strings built at run time use `translateTemplate('<Korean template>', {params})` with
  `{name}` slots, e.g. `translateTemplate('{n}쪽', {n: 3})`; the English value may be plural forms `{"one": ..., "other": ...}`
  chosen by `n`. `src/limn/viewer/tests/test_i18n.py` fails on a template without a translation and on Hangul left in the
  English chrome.
- **The agent contract is stable.** `pins.md` (its columns, markers and Korean header words) and the
  HTTP API (paths, JSON field names, state names) are read by agents in other repositories. Do not
  change them without a versioned migration plan.
- The app is called **Limn** everywhere. `tests/architecture/test_naming.py` fails on former names outside the
  README history section and `limn migrate`, and on personal data (real e-mails, home paths, host names).
  Use `alice@example.com` / `bob@example.com` style fixtures.
- Security invariants (see SECURITY.md): bind `127.0.0.1` by default and refuse a non-loopback bind unless
  `--auth trusted-proxy` (or the explicit `--i-know-this-is-insecure`); identity headers only from loopback or a
  configured proxy; tokens stored hashed; a v0.1 instance keeps behaving as v0.1; no public exposure paths.

## Pull requests

Keep changes focused, add or update tests with behaviour changes, and make sure CI is green.

A change to how the viewer looks or is operated, however small, is shown to the owner as a rendered before/after
proof of concept on four device classes before it merges. The device list and what counts as a proof of concept are in
[`docs/handbook/workflow.md`](docs/handbook/workflow.md) (§화면 변경은 PoC를 먼저 보인다).

## Releases

Before tagging a release, maintainers verify that the `main` push CI run succeeded for the exact release commit
and tag that SHA. Before publishing the GitHub Release, they repeat the check for the commit the remote tag identifies.
If the run is missing, unfinished, unsuccessful, or cannot be queried, publishing waits.
The commands are in the [Handbook release procedure](docs/handbook/workflow.md#릴리스).

## Contributor license agreement

Contributions are accepted only under [CLA.md](CLA.md). To agree, tick the CLA box in the pull request
template and add this sign-off line to each commit (`git commit -s` adds the `Signed-off-by` part):

```
Signed-off-by: Your Name <you@example.com>
I agree to the Limn CLA (CLA.md).
```
