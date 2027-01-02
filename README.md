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

<p align="center">English | <a href="README.ko.md">한국어</a> | <a href="https://dartworklabs.github.io/limn/guide.html">User guide</a></p>

Select what needs fixing as you read and leave a note. **Limn** finds the source file and lines behind the passage
and keeps them with your note as a **pin**, so a co-author or an AI agent edits exactly those lines.

- **[I got a review link](docs/README.md#your-first-pin)**

  Leave your first pin in the browser. There is no Limn to install.
- **[I want my manuscript reviewed](#install)**

  Install Limn and open the manuscript, then share it with your co-authors. For several papers,
  [serve them from one address](#serve-many-papers-from-one-address).
- **[I want an AI agent to make the edits](#work-with-an-agent)**

  The agent reads the pins and edits the source. You check the result.

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/site/static/film/film-desk.en.dark.jpg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/site/static/film/film-desk.en.light.jpg">
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/walkthrough/scene.dark.en.gif">
    <img src="docs/assets/walkthrough/scene.en.gif" alt="A sentence is selected in the PDF and a note is typed. A pin with its source lines appears, an agent edits those lines, and a person confirms the result." width="880">
  </picture>
</p>

Limn opens LaTeX, Typst, HWP, Word, Markdown, text and source files. It finds the lines behind a PDF through SyncTeX for
LaTeX and layout spans for Typst. In HWP and Word documents pins point to paragraphs. To look around before you
install TeX, [open the sample](docs/README.md#try-limn-without-tex) with `limn demo`.

## Install

Install Limn on the computer that will serve the documents. It runs on macOS and Linux and needs Git and
[uv](https://docs.astral.sh/uv/getting-started/installation/). A LaTeX manuscript also needs a TeX distribution and
Poppler. [Markdown and text files](docs/README.md#try-limn-without-tex) need neither.

Without TeX, [Docker](https://docs.docker.com/get-started/get-docker/) is enough: skip the TeX and Poppler steps below. When
`limn serve` finds no `latexmk`, it runs TeX in a container. The first time it makes the image, which takes
several minutes, longer on a slow connection, and about 1.4 GB of disk; later starts reuse it.
A PDF without its source opens the same way without Poppler; its image takes about 0.7 GB.

### macOS

With [Homebrew](https://brew.sh), install uv and Poppler, then TeX.

```bash
brew install uv poppler
brew install --cask mactex-no-gui
```

`mactex-no-gui` is [MacTeX](https://www.tug.org/mactex/) without its desktop apps. Skip it if you already have a TeX
distribution with `latexmk` and `synctex`. Then open a new terminal so the shell finds the TeX commands.

### Debian or Ubuntu

```bash
sudo apt install git curl latexmk texlive-latex-extra poppler-utils
curl -LsSf https://astral.sh/uv/install.sh | sh
```

These packages build with `pdflatex`. If your manuscript uses another engine, install that too. Then open a new
terminal so the shell finds `uv`.

Ubuntu 20.04 and Debian 11 are the oldest systems Limn has been tried on, with their own Git 2.25, Poppler 0.86,
latexmk 4.67 and TeX Live 2019. The packages of Fedora, Arch and Alpine are in the
[operations chapter](docs/handbook/operations.md#요구-환경) (in Korean).

### Install Limn

```bash
uv tool install git+https://github.com/dartworklabs/limn@v0.9.5
limn version
```

If the shell can't find `limn`, run `uv tool update-shell` and open a new terminal.
If you use SSH for GitHub, install from this address instead:

```bash
uv tool install git+ssh://git@github.com/dartworklabs/limn@v0.9.5
```

uv provides Python 3.10 or later if your system has an older one. The server uses only Python's standard library, and
the browser viewer includes PDF.js.

### Update Limn

`limn update` installs the newest release and leaves your pins and settings where they are.
[Instances](#keep-a-server-running) restart on the new version by themselves. Restart any
`limn serve` you started yourself.

```bash
limn update --dry-run
limn update
```

The first command only shows what would change. To go back, run `limn update --ref v<previous version>`.

If an update was cut off, for example by a lost connection, run `limn update` again. If the shell no longer finds `limn`,
run `uv tool uninstall dartwork-limn` and install it again as above. Your pins and settings stay where they are.

On Linux with systemd, the account that runs your instances can opt in to hourly checks with
`limn auto-update enable`. Install a release that includes this command and restart the instances
once first. Each running instance needs 15 idle minutes after startup, opening a document,
editing a draft or saving. Automatic checks in an open tab leave that clock alone. Limn also
waits for builds and document transfers to finish. If a restart fails, Limn restores the previous version offline.

Use `limn auto-update check` to preview, `limn auto-update status` to see the last result and
`limn auto-update disable` to stop future checks. Each account controls its own installation.

In **Settings**, select **Check for updates** to see the latest stable release. With automatic updates enabled,
the operator can list one or more existing owners in a single command, for example
`limn auto-update allow-viewer paper tailscale alice@example.com bob@example.com`.
Either owner can approve an update that restarts the account’s running servers. Each command replaces the list.
Use `limn auto-update deny-viewer` to revoke access for everyone.

## Run one server

Not sure which file is the main one, or what is missing? In the manuscript folder, run `limn doctor`. It changes
nothing. It finds the document, checks the tools and whether the document is open already, and prints the command to
run next. For one file, run `limn doctor paper.pdf`.

Open a terminal in an existing manuscript folder. Here `.` means that folder.
Replace `main.tex` with the name of your top-level LaTeX file.

**Use only a project you trust.** Its build scripts can run with your account's permissions.
`--auth local` gives local browser requests owner access. Use it only on your own single-user
computer and never share or forward this port.

```bash
limn serve --manuscript . --main main.tex --port 18300 --auth local
```

1. **Open the address.** Leave the terminal open. Open the URL next to `address` in your browser and wait for the PDF.
   Use Safari 17.4 (iOS 17.4), Chrome or Edge 119, Firefox 122 or newer. In an older one, pages stay blurred and
   search finds nothing.

   <img src="docs/assets/walkthrough/terminal.en.png" width="376" alt="The terminal after limn serve starts, with the URL next to address framed.">

2. **Drag over a sentence and leave a note.** Write the note and choose **Save pin**. **Details** shows the source file
   and lines the pin will point to.

   <img src="docs/assets/walkthrough/pdf.en.png" width="376" alt="The note box below the selected sentence, with Save pin at its bottom right.">

3. **Open the pin.** Select its number to read the note and see its location.

   <img src="docs/assets/walkthrough/pdf-pin.en.png" width="376" alt="The number 1 beside the sentence that was pinned.">

4. **Edit the source and rebuild.** After you change the `.tex` file in your editor, choose **Rebuild** at the top of
   the pin panel to see the result.

   <img src="docs/assets/walkthrough/pdf-rebuild.en.png" width="322" alt="The top of the pin panel says the manuscript is newer than the PDF, with a Rebuild button.">

Press **Ctrl+C** in the terminal to stop the server. Run the same command in the same folder to resume. The `state`
line shows where Limn keeps pins and builds.

This address opens only on your own computer. To let co-authors in, continue with
[Share a manuscript](#share-a-manuscript).

If the port is busy, omit `--port 18300` to pick a free one. [Troubleshoot startup or missing source lines](docs/README.md#troubleshooting).

### Move or rename a manuscript

Limn keeps pins outside the manuscript, in the folder on the `state` line, and names that folder after the
manuscript's path. Open the moved manuscript with its old state folder, and every pin is back in its place.

- **You renamed or moved the folder.** `limn serve` starts without pins and prints where they are. Stop it and
  start it again with the `--state-dir` it names. `limn doctor` puts that option into its command.
- **You keep the server running with `limn add`.** Write the new path after `MANUSCRIPT` in
  `~/.config/limn/<name>.env`, then run `limn start <name>`.
- **You changed computers.** Stop the server, copy the whole state folder to the new computer, and start with
  `--state-dir` and the path of the copy. The manuscript may be at another path there.
- **You cloned the repository again or made a worktree.** That is a second manuscript with pins of its own.

Inside the manuscript, rename, split and join files as you like: pins follow their text. When Limn cannot
tell for certain where a text went, it marks the pin as lost instead of moving it to a guess.

### Review a Typst manuscript

From a checkout of this version of Limn, install the server and its optional compiler together.
You need Rust with Cargo, Poppler and the fonts your paper uses. Install Fontconfig
(`fc-list`) for system fonts, including Korean fonts. Put Cargo’s binary directory on the server’s PATH.

```bash
uv tool install .
cargo install --locked --path typst
limn serve --manuscript /path/to/paper --main main.typ
```

Drag over a sentence, equation, table cell or image to review the source lines, including
those in included files. Save a note, ask a question or suggest replacement text.
Limn rebuilds after local edits. A failed build leaves the last good PDF on screen.
If the selection has no unique source range, you can still pin the region.

For a project with shared assets, use `--doc 'paper=Paper:paper::src/main.typ'`.
The compiler reads local inputs under the build root and does not download packages.
Vendor package sources locally and use relative imports. Generated content can map
to its definition. The LaTeX comparison PDF is unavailable for Typst.
See [build limits and deployment](docs/handbook/build-sync.md#typst-빌드).

### Review a HWP or Word document

`.hwp`, `.hwpx` and `.docx` files need neither Hancom Office nor Word. Limn draws them with free tools in
[Docker](https://docs.docker.com/get-started/get-docker/). Make the image once; it takes some minutes and about 0.7 GB.

```bash
limn para setup
limn serve --manuscript . --auth local --doc 'report=Report:report.hwp'
```

Drag over a sentence, a table cell or a text box. The pin points to its paragraph, and your agent edits that
paragraph in the original file with `limn para`. The rest of the file stays as it was, and the last 20 versions are kept.
Close the file in your word processor first. On a page header or footer, a displayed equation, an automatic number or
the text in a picture, the pin points to that area of the page instead of a paragraph.

```bash
limn para show report.hwp 41-43
limn para set report.hwp 41 --was 'The text now' --text 'The new text'
```

Lines and pages can break differently from Hancom Office or Word, whose fonts may not be distributed. Put the
fonts your document uses in a `fonts` folder beside it. Table rows and columns, pictures, formatting and Word text boxes
still need the word processor. Save an old `.doc` as `.docx` first. See
[tools and limits](docs/handbook/build-sync.md#hwpword-문서).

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

To compare two open documents, use [Side by side](docs/README.md#compare-documents-side-by-side).

| To review | What to use |
| --- | --- |
| A nested paper that needs files from the project root | `--doc 'main=Manuscript:.::paper/main.tex'` keeps the root available during the build. |
| Notes or code | `--doc 'notes=Notes:notes.md'` renders Markdown. `--doc 'code=Code:plot.py'` shows the original lines. Pins point into those files. |
| A PDF without its source | `--doc 'review=Review:review.pdf'` opens a view-only tab. |
| Figures drawn by code | Open the PDF and its element map with `--doc 'fig=Figures:figures.limnmap.json'`. Your figure repository writes both; [this guide](skills/limn/references/figure-map.md) has the code to start from. Pins point to the lines that drew the element when Limn can find them. Otherwise they mark the selected area. To redraw the figures from Limn, add `--doc-build 'fig=make_figures.sh'`, naming an executable in the manuscript folder. |

### Offer verdicts

Reviewers can record a decision such as **Accept** or **Hold** with one button. Put a word file next to
the document, named after it: `main.limnverdicts.json` for `main.tex`.

```json
{
  "format": "limn-verdicts/1",
  "verdicts": [
    {"key": "accept", "label": "Accept"},
    {"key": "hold", "label": "Hold"},
    {"key": "remove", "label": "Remove", "confirm": true}
  ]
}
```

List one to five words. `confirm` asks for a second press. For a figure document or a view-only PDF,
`"page": true` adds a row of verdict buttons under each page. Limn reads the file again when it changes.
It only records verdicts: what each one does is up to your repository's rules for agents.

### Write a manuscript in two languages

When one manuscript is the translation of another, open both and declare them a translation pair, the
source first. On an instance, `limn doc pair <name> ms en --restart` does the same.

```bash
limn serve --manuscript . --auth local \
  --doc 'ms=Paper (Korean):paper_kr.tex' --doc 'en=Paper (English):paper_en.tex' --pair ms=en
```

Limn matches the paragraphs of the two manuscripts from their structure, with no marks added to them.
The pair's link starts on, and the server keeps it for everyone. While it is on, `pins.md` gives each open
line pin whose anchor stands on text lines its place in the other language version (when the server can read
and align both manuscripts), and an agent puts an
edit that changes meaning into both manuscripts in one commit while wording-only edits stay in the pinned
document. Ask your agent to switch
the link off when you work on one language only: `pins.md` then says to edit only the pinned document.

While the link is on, `pins.md` also lists under `## 원문이 앞선 문단` the paragraphs whose source changed
after the translation last changed there, decided from the order of the commits in git. Ask your agent to
bring them up to date: it edits the translation, never the source. The list holds candidates, so a
paragraph that is not on it may still say something different.

In the browser, a switch beside the two documents turns the link on or off. While it is on, switching to
the other document's tab lands on the paragraph you were reading, a pin card's link button shows the
pin's place in the other language, the pin list gains a section of the paragraphs whose source is ahead,
and side by side opens the other document next to the one you read.

## Share a manuscript

Co-authors open the review in their own browsers. They can leave pins, reply, @mention someone,
assign a pin and confirm an agent's change, as the [user guide](docs/README.md#review-and-discuss)
describes. Deleted pins stay in Trash for 30 days.

By default Limn shares through [Tailscale](https://tailscale.com), a private network of your devices and
the people you invite. Limn never puts the review on the public internet.

### Before you share

1. **Keep private files outside the manuscript folder.** Read the [security guide](SECURITY.md).
2. **Set up Tailscale** on this computer and turn on [HTTPS certificates](https://tailscale.com/kb/1153/enabling-https)
   for your tailnet. If `tailscale` isn't found on macOS, see [using the Tailscale CLI](https://tailscale.com/kb/1080/cli).
3. **Invite each co-author** to your tailnet ([inviting users](https://tailscale.com/kb/1371/invite-users)).
   Each co-author installs Tailscale and signs in. Note the login each one uses, such as `bob@example.com`.
4. **Never use `tailscale funnel`.** It puts the server on the public internet.

### Share one session

Stop the local example first. Never forward a server running with `--auth local`.
Check that local port `18300` is free (`lsof -i tcp:18300` prints nothing) and that `tailscale serve status`
shows nothing on HTTPS port `18200`.

The commands below start the review with a fresh, private state directory, so the notes you left
locally stay private. To share those notes instead, replace the `shared=$(mktemp …)` line with
`shared='<state path>' &&`, using the `state` path the local server printed.
Replace the logins with yours and your co-authors', then run this block from the manuscript folder.

```bash
base="${XDG_DATA_HOME:-$HOME/.local/share}/limn/reviews"
mkdir -p "$base" &&
  shared=$(mktemp -d "$base/review.XXXXXXXX") &&
  limn member add --state-dir "$shared" alice@example.com --role owner &&
  limn serve --manuscript . --main main.tex --port 18300 \
    --state-dir "$shared" --auth tailscale --allow alice@example.com,bob@example.com
```

`limn member add` makes you the owner, who can manage access and empty Trash. Everyone else on the
`--allow` list joins as an editor.

1. Wait for Limn to print `address` before setting up Serve. Record the `state` path.
   To resume this review, run just the `limn serve` command with that path as `--state-dir`.
   Running the full block starts a new review.
2. In another terminal, run `tailscale serve --bg --https=18200 http://127.0.0.1:18300`
   and share the HTTPS URL with your co-authors.
3. When finished, run `tailscale serve --https=18200 off` **before** stopping Limn or reusing the port.

### Choose who can join

**Without `--allow`, everyone on your tailnet who can reach this computer can collaborate.**
`--allow` admits only the listed logins. `--members-only` admits the people `limn member list` shows:
those you added with `limn member add`, and anyone who left a pin or a reply while it had neither option.
With both options, a person on either list can join. Each person has a role:

| Role | What they can do |
| --- | --- |
| `owner` | Everything, including managing access and emptying Trash |
| `editor` | Leave, edit, close, confirm, delete and restore pins, reply and rebuild. People without a role are editors |
| `viewer` | Read the document, pins and replies |
| `agent` | Process pins through the API. Agents can't confirm changes or give verdicts |

Assign roles with `limn member add` or `limn member role`, using `--state-dir` for a plain `limn serve`
or the instance name for an [instance](#keep-a-server-running). An owner can also open **Settings** → **Access**
in the viewer and choose **Manage from the viewer**. The next screen shows who gets in now: check the people to keep
and choose **Manage from the viewer** again.

<img src="docs/assets/walkthrough/access.en.png" width="640" alt="The Access screen with the Manage from the viewer button and two members, an owner and an editor.">

Then only the people listed there can join, and `--allow` and `--members-only` no longer apply. If Limn can't read the
access file, it turns away everyone who signs in through Tailscale. Agents with a token can still connect.

With `--auth tailscale`, a request to `127.0.0.1` without identity headers or a token counts as an agent,
unless you start the server with `--no-agent-loopback`. Agents can't confirm a review. Under
`--auth local`, the same request counts as you, the owner.

**Behind an authenticating reverse proxy**, use `--auth trusted-proxy` and specify `--trusted-proxies`.
This is the only mode that may bind outside loopback.

Limn believes whoever the proxy names, so check three things first. The proxy must write the header given
with `--proxy-user-header` itself on every request, also when the visitor sent one, and the one given with
`--proxy-email-header` if you use it. So must it write the one given with `--proxy-name-header`: if it doesn't, give both options the same header, or visitors choose the name
others see. And nothing else may reach the server: no `tailscale serve`, no second proxy, and no other
account on the computer, since every request from a trusted address can name anyone.

## Keep a server running

On Linux with systemd and Tailscale, a named **instance** runs as a user service and restarts after a failure.
It starts when you log in. To start it at boot without logging in, run `loginctl enable-linger` once.
Its default state directory is separate from the local example.

**On macOS**, run `limn serve` in a terminal you leave open. `caffeinate -i limn serve …` keeps the Mac
from sleeping while the review runs. Use a Linux machine for reviews that run for weeks.

**Use a new instance name for each new review.** Replace `paper2` throughout the examples below
with a name you haven't used before. `limn remove` keeps the state directory. Reusing the name
can bring back old pins and give previous members access to the new manuscript.

1. From the manuscript folder, run `limn add paper2 --manuscript . --main main.tex --no-start`.
   This prepares the configuration without starting the service.
2. For a members-only review, set `MEMBERS_ONLY=1` in `~/.config/limn/paper2.env`.
3. Register the first owner with `limn member add paper2 alice@example.com --role owner`,
   substituting your Tailscale login. Repeat with each co-author's login and
   [role](#choose-who-can-join) (`editor` to leave pins, `viewer` to read).

| Task | Command for the instance named `paper2` |
| --- | --- |
| Start the service and set up Tailscale Serve | `limn start paper2` |
| Check the service and find its HTTPS URL | `limn status paper2` or `limn url paper2` |
| Print instructions for the repository's `AGENTS.md` | `limn snippet paper2` |
| Stop the service, keeping the Tailscale Serve entry | `limn stop paper2` |
| Update Limn and restart running instances | `limn update` |

**On a server several people share**, only root and the one account set as Tailscale's operator can change
Tailscale Serve. If `limn add` or `limn start` stops with `Access denied: serve config denied`, ask the
server's administrator to install `limn-tailnet` and allow your account; then open the instance with
`limn start paper2`. Don't run the `sudo tailscale set --operator=$USER` that the error suggests: the current
operator would lose that role.

The administrator [installs Limn](#install-limn) in their own account and runs `limn tailnet-setup`, which prints
the commands. It is done once per machine; the accounts of the chosen group can then publish their own servers
without a password. That includes servers other than Limn, so the administrator should first read
[the installation section of the handbook](docs/handbook/instances.md#운영자가-아닌-계정의-테일넷-공개) (in Korean)
and choose a group of trusted accounts only.

If `.limn/claims.json` assigns a document to another instance, use the URL Limn prints.
Enable `--git-pull` only if you trust everyone who can push to the upstream branches. With it, Limn
pulls merged changes from the upstream branch before each rebuild. We recommend protecting that branch
on GitHub and changing it only through pull requests, because Limn builds and shows whatever reaches
it, commits of agents included. Automatic pulls require local `main` tracking `*/main`. A manual
rebuild tries to pull from the current branch's upstream even on other branches.

## Serve many papers from one address

A **home** is one server for all the papers of a lab. You set it up once. After that people open one address, add a
paper in the browser, choose one and review it, and their agents work at the same address. Each paper keeps its own
pins. It needs [Docker](https://docs.docker.com/get-started/get-docker/), since a home builds papers only in containers,
and keeps one list of people. They see every paper, except those you open to chosen people only.

```bash
limn home init papers --owner alice@example.com
limn home github add example
limn url papers
```

1. `init` puts you on the list as the owner, and starts the server as a user service that restarts after a failure.
   Use your own Tailscale login. On a computer of your own, add `--auth local` and nobody else can open it.
2. `github add` asks for a [fine-grained token](https://github.com/settings/personal-access-tokens/new) of that user or
   organization with read access to **Contents** and **Metadata**, and asks before it keeps one, showing the
   repositories it opens. Editors can connect every one of them, so choose the repositories when you make the token.
3. Open the address, choose **Add paper**, then a repository, a branch and the main file. Limn fetches it, makes the PDF and
   looks for new commits every minute. Code and manuscript may be in one repository.
4. Let people in under **People**, or with `limn member add papers bob@example.com --role editor`. To show a paper to some
   of them only, open its **···** menu and choose **Who can see it**. Nobody else finds it in the list. A group saves you
   from choosing the same people again.

| Task | Command |
| --- | --- |
| Bring an instance in with its pins | `limn home import paper2`. Its old address keeps working until `limn home settle paper2` |
| Offer manuscripts that are folders of this machine to the owners | `limn home roots add /srv/papers` |
| Have a paper that is a folder come from GitHub, or change its branch | **Get it from GitHub** or **Change the branch** in its **···** menu, or `limn home follow <paper>`. Pins stay |
| See the papers, take one off the list | `limn home papers`, `limn home remove <paper>`. Pins are kept |
| List a Limn that runs elsewhere | `limn home link add https://limn.example.ts.net:18015/ --title "Heat pump review"`. Its paper and pins stay there |
| Keep backups on another disk | `limn home backup --to /mnt/backup`. One is made every day and kept for 14 days |
| Put pins back | `limn home restore <file>` |
| Start, stop, update | `limn start papers`, `limn stop papers`, `limn update` |

To connect an agent, choose **Connect agent** on the page of the home, copy the text and give it to the agent. The agent
adds the home as an [MCP](https://modelcontextprotocol.io) server, and you press **Allow** on the page that opens. An
app that takes an MCP address needs only `https://<your home>/mcp`. Then say "check the pins" in the paper's folder. For
a computer that cannot open a browser, **Other ways** has a command with a one-time code. On Linux without systemd run
`limn home run`. On macOS a home runs with `--auth local`, on a computer that only you log in to, or behind your own
login page (`--auth trusted-proxy`).

The handbook has [everything about homes](docs/handbook/home.md) (in Korean).

## Work with an agent

An AI coding agent such as Claude Code or Codex can process pins. It reads them, edits and commits
the source, and closes each pin with a note for a person to check.

<img src="docs/assets/walkthrough/review.en.png" width="322" alt="A pin the agent closed: its reply and commit, the sentence before and after, and the Changes, Reply and Confirm buttons.">

1. **Install the Limn skill.** The skill tells the agent how to read and close pins. `limn connect` has done this for a
   home. For an instance and Claude Code, run:

   ```bash
   limn skill --install ~/.claude/skills/limn
   ```

   For another agent, install it in a folder that agent can read and name its `SKILL.md` in the paper repository's
   `AGENTS.md`. When a Limn server starts, it updates the skill its own account has in `~/.claude/skills/limn`,
   `~/.codex/skills/limn` or `~/.agents/skills/limn` to its version, so once `limn update` has restarted the server
   there is nothing to do. A skill you edited is left alone. For a skill in any other folder, account or computer, run
   the command again there after an update.
2. **Create an API token.** For an instance, `limn token create paper2 --save` writes
   `~/.config/limn/paper2.token` for agents on the server. For a remote agent, `limn token create paper2`
   displays the token once. For a plain `limn serve`, use `limn token create --state-dir <state path>`.
   Keep tokens out of the repository. Under `--auth local`, a request without a token counts as you,
   so the agent's closes would skip your review.
3. **Tell the agent where the review is.** For an instance, paste the output of `limn snippet paper2`
   into the paper repository's `AGENTS.md`. For a plain `limn serve`, give the agent the address and
   where it finds the token.
4. **Ask it to process the pins**, for example “Process the open Limn pins.”
5. **To keep it on the review while you read**, add “Keep watching for new pins.” The agent then runs
   `limn wait paper2`, or `limn wait --url <address>` from another computer. The command ends once a pin is
   waiting for the agent and nobody has touched the pins for five minutes, so the agent doesn't start while you
   are still adding pins. This works best with an agent that wakes up when a background command ends, as Claude
   Code does.

The agent follows the skill. Before writing anything, it reads `GET /pins.md` with its token and
[checks the requester](skills/limn/SKILL.md#authentication) on the `요청자:` (requester) line, stopping if the
identity is wrong. `pins.md` uses Korean headings in every viewer language. The agent skips pins
claimed by others, assigned to a person or awaiting review. For each edit request it works on, it claims
the pin, edits and commits the source, rebuilds the PDF when the document has one to build, and closes
the pin with a `reply`, the commit or pull request (`ref`) and the edited lines (`changes`). It answers
questions in the thread. A person then [checks the change](docs/README.md#check-an-agents-change)
and chooses **Confirm**, or sends a **Reply** to reopen the pin. Agents never confirm.
See the skill for [other pin types](skills/limn/SKILL.md#which-file-to-read).

**Commit where Limn reads.** Changes and the rebuilt PDF come from the manuscript folder Limn serves.
If the agent works in another checkout or branch, merge its commits into that folder, or push them to
the branch the folder tracks and run the server with `--git-pull`, which fast-forwards from the upstream.

## Documentation

- The [user guide](https://dartworklabs.github.io/limn/guide.html) ([Markdown source](docs/README.md)) and the
  [agent skill](skills/limn/SKILL.md)
- To read the HTML guide locally, run `uv run --locked tools/build_docs.py` from the repository root
  and open `build/docs/guide.html` in your browser.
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
