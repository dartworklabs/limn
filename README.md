<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/wordmark-dark.svg">
    <img src="docs/assets/brand/wordmark-light.svg" alt="Limn" height="72">
  </picture>
</h1>

<p align="center"><strong>Point at a spot in the PDF, reach the source line.</strong></p>

<p align="center">
  <a href="https://github.com/dartworklabs/limn/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/dartworklabs/limn?style=flat-square&amp;label=release&amp;labelColor=6b6a66&amp;color=3b3c42"></a>
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/github/license/dartworklabs/limn?style=flat-square&amp;labelColor=6b6a66&amp;color=3b3c42"></a>
  <a href="https://github.com/dartworklabs/limn/actions/workflows/ci.yml"><img alt="CI status" src="https://img.shields.io/github/actions/workflow/status/dartworklabs/limn/ci.yml?branch=main&amp;style=flat-square&amp;label=CI&amp;labelColor=6b6a66"></a>
</p>

<p align="center">English | <a href="README.ko.md">한국어</a> | <a href="https://dartworklabs.github.io/limn/">User guide</a></p>

**Limn** lets you leave a note on a PDF and see which lines of LaTeX to edit. Drag over a sentence
and ask, “Can we define this term here?” Limn uses SyncTeX to find the `.tex` file and lines.
It saves the location and your note together as a **pin**. You, a co-author or an agent can then
edit the source. Review the result in your browser.

- **Got a review link?** Open it in your browser and [leave your first pin](docs/README.md#your-first-pin). No installation needed.
- **Hosting a review?** [Install Limn](#install) and [open a LaTeX project](#run-one-server), or [try it with Markdown](docs/README.md#try-limn-without-tex).
- **Working with others?** [Share a manuscript](#share-a-manuscript) or [connect an agent](#for-agents).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/app-dark.png">
    <img src="docs/assets/app-light.png" alt="A paper in Limn with three open pins linked to source lines 18, 20 and 30" width="880">
  </picture>
</p>

## Install

On the computer that will serve the documents, use Python 3.10 or later, Git and
[uv](https://docs.astral.sh/uv/). The Python server uses only the standard library.
The browser viewer includes PDF.js.

```bash
uv tool install git+https://github.com/dartworklabs/limn@v0.4.77
limn version
```

If you use SSH for GitHub, the install URL is `git+ssh://git@github.com/dartworklabs/limn@v0.4.77`.

**For LaTeX**, also install a TeX distribution with `latexmk`, `synctex` and your manuscript's
engine (typically `pdflatex`), plus Poppler (`pdfinfo`, `pdftoppm`, `pdftotext`).
[Markdown and text files](docs/README.md#try-limn-without-tex) need no build tools.

## Run one server

Open a terminal in an existing manuscript folder. Here `.` means that folder.
Replace `main.tex` with the name of your top-level LaTeX file.

**Use only a project you trust.** Its build scripts can run with your account's permissions.
`--auth local` gives local browser requests owner access. Use it only on your own single-user
computer and never share or forward this port.

```bash
limn serve --manuscript . --main main.tex --port 18300 --auth local
```

1. Leave the terminal open. Open the URL printed next to `address` in your browser and wait for the PDF.
2. Drag across a sentence. Choose **Details** to check the source file and lines, write a note and
   select **Save pin**. For a quick note, use **Save** in the box beneath the selection.
3. Open the numbered pin to see the note and location. After editing the `.tex` file in your editor,
   choose **Rebuild PDF** to check the result.
4. Press **Ctrl+C** in the terminal to stop the server. Run the same command in the same folder
   to resume. The `state` line shows where Limn keeps pins and builds.

If the port is busy, omit `--port 18300` to pick a free one. [Troubleshoot startup or missing source lines](docs/README.md#troubleshooting).

## Review other documents

To open a paper and response letter in separate tabs, stop the previous server and use one `--doc`
per file. Use this command from a folder containing both files.

```bash
limn serve --manuscript . --auth local \
  --doc 'main=Manuscript:main.tex' --doc 'reply=Response:response.tex'
```

Use `--main` or `--doc` in a command, never both. Each `--doc` gives a stable key, tab title and
path relative to the manuscript folder. Keep the original paper first with the key `main`
to retain its pins and build history.

| To review | What to use |
| --- | --- |
| A nested paper that needs files from the project root | `--doc 'main=Manuscript:.::paper/main.tex'` keeps the root available during the build. |
| Notes or code | `--doc 'notes=Notes:notes.md'` renders Markdown. `--doc 'code=Code:plot.py'` shows the original lines. Pins point into those files. |
| A PDF without its source | `--doc 'review=Review:review.pdf'` opens a view-only tab. |
| Figures drawn by code | Open the [PDF and element map](docs/handbook/build-sync.md#그림-문서) with `--doc 'fig=Figures:figures.limnmap.json'`. Pins point to the lines that drew the element when Limn can find them. Otherwise they mark the selected area. Owners can set a build command with `limn doc build`. |

## Share a manuscript

Co-authors can reply, ask questions, @mention someone, assign a pin and inspect its diff.
A document can offer up to five [verdicts](docs/handbook/viewer.md#판정-핀) such as **Accept** or **Hold**.
Once saved, a verdict cannot be changed. Deleted pins stay in Trash for 30 days.

**Check access before sharing.** Keep private files outside the manuscript folder. Never expose
Limn directly to the internet or use `tailscale funnel`. Read the [security guide](SECURITY.md) first.

- **Tailscale** is the default for `limn serve` without `--auth`. Limn listens on `127.0.0.1` and trusts
  identity headers from [`tailscale serve`](docs/handbook/operations.md#tailscale-serve-뒤에서).
  [Set up Serve](#share-one-session) and open the tailnet HTTPS URL. A direct local request
  without identity headers defaults to the legacy agent role, which cannot confirm a review.
- **Everyone on the tailnet who can reach the port can collaborate by default.** Restrict access
  with `--allow` or `--members-only` and assign roles with `limn member`. Owners can switch to
  [managed access](docs/handbook/instances.md#뷰어에서-접근을-관리하기) in the viewer. Then `people.json`
  alone admits people and those two flags are ignored. An unreadable `access.json` blocks all
  users identified by headers.
- **Behind an authenticating reverse proxy**, use `--auth trusted-proxy` and specify `--trusted-proxies`.
  Use only this mode to bind outside loopback.

### Share one session

Stop the local example first. Never forward a server running with `--auth local`.
On a private tailnet, check that local port `18300` is free and HTTPS port `18200` has no
existing Serve entry.

**By default, sharing the same manuscript folder also shares your earlier local notes.**
The commands below create a fresh, private state directory for each review. Check that `base`
is outside the manuscript folder. Replace the two logins with yours and your co-author's,
then run this block from the manuscript folder.

```bash
base="${XDG_DATA_HOME:-$HOME/.local/share}/limn/reviews"
mkdir -p "$base" &&
  shared=$(mktemp -d "$base/review.XXXXXXXX") &&
  limn serve --manuscript . --main main.tex --port 18300 \
    --state-dir "$shared" --auth tailscale --allow alice@example.com,bob@example.com
```

1. Wait for Limn to print `address` before setting up Serve. Record the `state` path.
   To resume this review, run just the `limn serve` command with that path as `--state-dir`.
   Running the full block starts a new review.
2. In another terminal, run `tailscale serve --bg --https=18200 http://127.0.0.1:18300`
   and share the HTTPS URL with your co-authors.
3. When finished, run `tailscale serve --https=18200 off` **before** stopping Limn or reusing the port.

### Keep a server running

On Linux with systemd and Tailscale, a named **instance** runs as a user service.
Its default state directory is separate from the local example.

**Use a new instance name for each new review.** Replace `paper2` throughout the examples below
with a name you haven't used before. `limn remove` keeps the state directory. Reusing the name
can bring back old pins and give previous members access to the new manuscript.

1. From the manuscript folder, run `limn add paper2 --manuscript . --main main.tex --no-start`.
   This prepares the configuration without starting the service.
2. For a members-only review, set `MEMBERS_ONLY=1` in `~/.config/limn/paper2.env`.
3. Register the first owner with `limn member add paper2 alice@example.com --role owner`,
   substituting the owner's Tailscale login. Repeat with each co-author's login and
   [role](docs/handbook/instances.md#접근-토큰과-멤버) (`editor` to leave pins, `viewer` to read).

| Task | Command for the instance named `paper2` |
| --- | --- |
| Start the service and set up Tailscale Serve | `limn start paper2` |
| Check the service and find its HTTPS URL | `limn status paper2` or `limn url paper2` |
| Print instructions for the repository's `AGENTS.md` | `limn snippet paper2` |
| Stop the service, keeping the Tailscale Serve entry | `limn stop paper2` |
| Preview an update across instances | `limn update --dry-run` |

If `.limn/claims.json` assigns a document to another instance, use the URL Limn prints.
Enable [`--git-pull`](docs/handbook/build-sync.md#자동-확인) only if you trust everyone who can push to
the upstream branches. Automatic pulls require local `main` tracking `*/main`.
A manual rebuild tries to pull from the current branch's upstream even on other branches.

## For agents

Give the agent the [Limn skill](skill/SKILL.md) and an API token. For an agent on the server,
`limn token create paper2 --save` writes `~/.config/limn/paper2.token`. For a remote agent,
`limn token create paper2` displays the token once. For a standalone `limn serve`, replace
`paper2` with `--state-dir` and the path printed next to `state`, omitting `--save`.
Keep tokens out of the repository.

The steps below cover ordinary edit requests. See the skill for [other pin types](skill/SKILL.md#processing-pins).

1. Before writing anything, including a claim, the agent requests `GET /pins.md` with the same
   bearer token it will use for writes. It [checks the requester](skill/SKILL.md#authentication)
   on the `요청자:` line and stops if the identity is wrong. It skips pins claimed by others,
   assigned to a person or awaiting review.
2. It claims one pin just before editing, then closes it with a `reply` describing the change,
   a commit or pull request reference (`ref`) and the lines edited (`changes`).
3. A person reviews the change and chooses **Confirm** or sends a **Reply** without an @mention
   to reopen the pin. Agents never confirm.

## Documentation

- [User guide](docs/README.md) and [agent instructions](skill/SKILL.md)
- To read the HTML guide locally, run `uv run --locked tools/build_docs.py` from the repository root
  and open `build/docs/index.html` in your browser.
- [Security](SECURITY.md), [contributing](CONTRIBUTING.md) and [release notes](CHANGELOG.md)
- Run `limn serve --help` for options including `--state-dir`, `--ui-lang` and `--max-connections`.
- In Korean, the [System Handbook](docs/handbook/index.md) covers [server options](docs/handbook/operations.md#실행-인자),
  [connection limits](docs/handbook/operations.md#선택형-연결-입장-상한), [instance commands](docs/handbook/instances.md#명령)
  and the [HTTP API and `pins.md` format](docs/handbook/api.md), which stay the same across viewer languages.
- [Design decisions](docs/adr/index.md) include [access control](docs/adr/0002-access-control.md)
  and [connection limits](docs/adr/0016-optional-connection-admission.md).

## License

Limn is licensed under [AGPL-3.0-only](LICENSE). Commercial licenses are available from Dartwork
through GitHub issues. See [third-party notices](THIRD_PARTY_NOTICES.md) and [trademarks](TRADEMARKS.md).

## History

Limn started on 2026-09-21 as the `manuscript-pin-picker` skill of the writing-agent-playbook
repository (server `scripts/pin_server.py`). Its instance manager `bin/pin-viewer.sh`
(systemd units `pin-viewer@<name>`, from 2026-09-23) lived in a dotfiles repository.
On 2026-09-25 both moved here with their history (`git filter-repo`, merged with
`--allow-unrelated-histories`) and were renamed Limn. Personal data in the imported history
was replaced with placeholders.

### Migrating from `pin-viewer@<name>`

1. [Install Limn](#install) and preview the changes with `limn migrate --dry-run`.
2. Run `limn migrate` to copy configs from `~/.config/pin-viewer/` to `~/.config/limn/`.
   It keeps the old files and points to existing state. You can run it again safely.
3. For each instance, follow the printed commands to disable the old unit and start Limn.
   To move state as well, run `limn migrate --move-state paper2` with your instance name
   **between** those two commands, while both units are stopped. This moves the instance's
   directory from `~/.local/share/pin-viewer/` to `~/.local/share/limn/`.
4. Use the printed `limn status` command to check for an active service, local HTTP 200,
   the same ports, tailnet URL and open pin count.

Once every instance runs under `limn@`, you can remove `~/.config/systemd/user/pin-viewer@.service`,
`~/.config/pin-viewer/` and the old `~/.local/bin/pin-viewer`.
