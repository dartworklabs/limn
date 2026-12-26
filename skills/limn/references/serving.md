# Opening a manuscript for the user

## 1. Ask `limn doctor`

```bash
limn doctor <folder or file>
```

It ends with `Next`, the one thing to do. Its commands carry the right folder, main file and options for this machine, so copy them as printed.

| It says | What to do |
| --- | --- |
| `Open now` … `yes` | Give the user that address. Start nothing: a second server would split the pins |
| `may include some that were left on …` | The pins it brings back may be another document's. Name both to the user before you work on those pins |
| `Several documents are here` | Ask the user which one they mean, by title or file name, and run the line of that one. Do not pick for them |
| `Also there: …` | It chose the file named `main`. If the user's words fit another one better, run `limn doctor` on that file; otherwise say which one you opened |
| `missing: …` | Tell the user what is missing and the choices it prints. Installing a TeX distribution or using `sudo` is theirs to decide and do |
| `Rename it` or `Move …` | Tell the user which file and why. Their files are theirs to rename or move, so do it only when they say so, then run `limn doctor` again |
| `.limn/claims.json cannot be used` | Show the user the reason it prints. The file says which address keeps the pins of the document, so do not delete it or get around it |
| `Limn does not open …` | Ask the user to save it as `.docx` or as PDF, or do it if a converter is at hand, then run `limn doctor` on that file. With `.docx` you can find and edit the text of a pin; with PDF you only see where it lies |
| `make the image` … `limn para setup` | Run it before `limn add`, in the background: it takes minutes. An instance does not make the image by itself |

`limn: command not found`: install it (§5). A `limn` that prints its list of commands instead of an answer is older than `doctor`: `limn update` brings it up to date and restarts the instances of this account, so ask first when others use them.

## 2. Choose where it opens

`Next` offers a command for this computer and one for other devices. Decide by where the user reads, not by where you run.

| The user reads | Take |
| --- | --- |
| At the machine you run on | "On this computer only" |
| On a phone, a tablet or another computer, or reaches this machine over SSH | "On your phone and your other computers too". Run it as printed: the login after `--allow` is the one this machine is signed in to Tailscale with, and it has to be the user's (on a shared machine, ask). The address of the first kind does not open there |
| Together with other people | The second one, then `limn member add <name> <login>` for each. Ask for the login each of them uses with Tailscale. They need Tailscale and an invitation to the tailnet or to this machine |

If you cannot tell, open it for this computer and say in one sentence that you can put it on the phone too.

## 3. Run it and check

`limn serve` runs until it is stopped, so start it in the background, with its log outside the manuscript folder:

```bash
log=$(mktemp); nohup limn serve … > "$log" 2>&1 &
sleep 5; cat "$log"
```

Take the address from the line that starts with `address`; the port is chosen at each start. With `--main` on a LaTeX file the line appears once the first build has ended, which takes as long as the manuscript needs; with `--doc` it appears at once and the build goes on behind it. When `doctor` says that the first start makes an image, tell the user before you start how long it takes and how much disk, as `Tools` prints it, and keep looking at the log.

Where `Next` prints a `limn serve` and a `tailscale serve` for other devices, both have to stay: start the first one in the background as above, wait for its `address`, then run the second.

`limn add` waits up to four minutes until the server answers and prints the address for other devices. Give it that time. The `--no-build` in its command only saves a build at every restart: the first start still makes the PDF, and after an edit the viewer's rebuild button or `POST <address>api/rebuild` makes a new one.

Then look before you announce it:

- `curl -s <address>api/build` answers `"state": "ok"`, or `"idle"` for Markdown and text, which have no build. While it says `running`, wait and look again. On `fail`, or `ok_errors` for a PDF made in spite of errors, tell the user what `errors` says; the viewer shows the same.
- For an address that other devices open, `tailscale serve status` says `(tailnet only)` beside it. If it says `Funnel on`, the manuscript is on the public internet: run `tailscale funnel --https=<port> off`, and tell the user.

Tell the user, in their language and in a few lines:

- the address, on a line of its own, and on which devices it opens
- which document it shows; for a PDF without its sources, that a pin holds the page and the region but no source lines
- how to begin: drag over a sentence, write a note, save the pin, then ask you to process the pins
- that they can ask you to stop it, or do it themselves: `kill <pid>` for a server you started, `limn stop <name>` for an instance. Its pins stay

## 4. Rules for every server

| Item | Rule |
| --- | --- |
| One server per document | Never start another one for a document that is open, set up, or claimed in `.limn/claims.json`, and do not pass `--ignore-claims` on your own ([api.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md) §문서 담당 선언, "document claims") |
| Binding | `127.0.0.1` (the default). Never `0.0.0.0`; only an operator runs `--bind` behind an authenticating proxy |
| Other devices | `tailscale serve` only. Never `tailscale funnel` (public internet), and never `--auth local` behind it: that makes every visitor the owner |
| Who gets in | Without `--members-only` or `--allow`, everyone on the tailnet can read and write. Widen access only when the user names the people. An owner may switch an instance to managed access, after which `people.json` alone admits people and the owner manages members from the viewer (`GET /api/access` and the member POSTs are owner-only; `--allow` and `--members-only` are then ignored) |
| Host / Origin check | Unknown `Host` or cross-origin `Origin` gets `403`. `--no-origin-check` is an escape hatch only |
| Stopping | Stop by the process id of the server you started, never with `pkill -f limn`. `tailscale serve --https=<port> off` ends a forwarding you set up by hand. `limn remove <name>` deletes an instance's configuration and keeps its pins |

General guidance on serving results to a user may allow other bindings; Limn is the exception and is fixed to `127.0.0.1` + `tailscale serve` ([operations.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/operations.md) §보안 제약).

**Who shows up as a person.** Opening the viewer does not register new readers; a person is recorded only after a real authorized changing POST. A reader with no stored record or pin participation is absent from people and mention candidates; the owner must explicitly register viewers with `limn member add`.

## 5. Install and update

`uv tool install git+https://github.com/dartworklabs/limn@v0.8.2`, then check with `limn version`.

- LaTeX needs `latexmk`, `synctex` and Poppler, or Docker, in which Limn then runs them. Typst needs the matching `limn-typst` helper on PATH. Typst and a PDF without its source also need Poppler, or Docker in its place. Markdown and text need nothing.
- On Linux, run `limn auto-update status` as the service owner to check the schedule. Only enable hourly updates with `limn auto-update enable` when the owner requests them. This affects all managed instances sharing that account's installation. Use `limn auto-update check` to inspect a candidate without installing it.
- If a proxy shares a port number, first run `limn update --ref v0.4.82` once. The readiness check reads only the running version and needs no agent token.
- For HWP or Word, the machine needs Docker. Run `limn para setup` once (minutes, about 0.7 GB); a managed instance never does it by itself. With `rhwp` and Poppler (HWP) or LibreOffice and Poppler (Word) on PATH, Docker is not used.

## 6. Several documents and other options

After `limn add`, `limn snippet <name>` prints the block to paste into the paper repository's AGENTS.md so that agents find the instance, and its claim entry: committing that to `.limn/claims.json` keeps other instances off these documents. Offer both when the manuscript is in a repository that others use. Operator guide: [instances.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/instances.md).

`--doc` (repeatable) serves several documents of one paper on one address, such as the manuscript, the response letter and a figure. `limn doc add <name> --doc '<key>=<name>:<path>'` adds one to an instance. The path decides the kind:

| Path | Document |
| --- | --- |
| `.tex` | LaTeX. For a main file below the manuscript folder that reads files above its own: `--doc 'main=Manuscript:.::sub/main.tex'` |
| `.typ` (`--doc paper=Paper:paper::src/main.typ`) | Typst |
| `.hwp`, `.hwpx`, `.docx` | HWP or Word: pins carry paragraph numbers (not for `--main`; an old `.doc` must be saved as `.docx` first) |
| `.pdf` | View-only |
| ending in `.limnmap.json` (lower case) | Figure document: Limn imports the PDF its element map names. How to write both: [figure-map.md](figure-map.md) |
| `.md` | Markdown: the viewer draws its source, with no build (not for `--main`) |
| A plain-text or source-code file whose suffix is on a closed list of 48 (`.txt`, `.py`, `.json`, `.yaml`, `.toml`, `.bib`, `.sh`, `.js`, … in any case; never `.typ`, `.ipynb`, `.env`, `.pem`, `.key` or a file without a suffix) | Text: the viewer shows its lines as they are, with no build |

**Figures whose renders are not committed:** an operator gives the figure document one build command, an executable file of the manuscript tree that writes the PDF and the map ([build-sync.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/build-sync.md) §그림 문서의 빌드 명령).

- One-off: `--doc-build <key>=<path>` (relative to `--manuscript`).
- On an instance: `limn doc add <name> --doc '<key>=<name>:<folder>::<map>' --build <path> --restart` (with the command, the map need not exist yet: a fresh clone renders on the first build), and `limn doc build <name> <key> <path> --restart` to change it.

Other arguments (`--git-pull`, `--label`, `--accent`, …): `limn serve --help` and [operations.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/operations.md).
