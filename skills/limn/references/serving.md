# Starting a viewer for the user

Work through the four parts in order: install, check the port and the document claims, run, expose.

## 1. Install (once)

`uv tool install git+https://github.com/dartworklabs/limn@v0.5.1`, then check with `limn version`.

- On Linux, run `limn auto-update status` as the service owner to check the schedule. Only enable hourly updates with `limn auto-update enable` when the owner requests them. This affects all managed instances sharing that account's installation. Use `limn auto-update check` to inspect a candidate without installing it.
- If a proxy shares a port number, first run `limn update --ref v0.4.82` once. The readiness check reads only the running version and needs no agent token.
- For Typst, the server needs the matching `limn-typst` helper on PATH.
- For HWP or Word, the machine needs Docker. Run `limn para setup` once (minutes, about 0.7 GB); a managed instance never does it by itself. With `rhwp` and Poppler (HWP) or LibreOffice and Poppler (Word) on PATH, Docker is not used.

## 2. Check the port and the claims (mandatory)

Never bind without checking.

```bash
ss -ltnp 2>/dev/null | grep ":<port> " || lsof -i tcp:<port>
```

- **One instance per document.** Before reusing or starting an instance for a paper repo, read `.limn/claims.json` at the root of the repository that holds the document - a submodule's own root for a document inside it (format `limn-claims/1`: each instance `url` with the `documents` it serves, as repo-relative paths). If an entry claims your document, use that URL; never start another instance for a claimed document, and do not pass `--ignore-claims` on your own. If that URL does not answer, ask the owner. `limn add`, `limn doc add`, `limn start` and `limn serve` refuse a claimed document (`limn: refusing to ...: ... claimed by another Limn instance ...`) and name the URL to use ([api.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md) §문서 담당 선언, "document claims").
- If it is an existing instance for the same `--manuscript`, reuse it; do not start another.
- Without `--port` the server picks a free port and prints it in the startup log.
- To stop a one-off server, do not `pkill -f limn`; use `pid=$(lsof -ti tcp:<port>); [ -n "$pid" ] && kill $pid`.

## 3. Run

**One-off:** `limn serve --manuscript <dir> [--main main.tex | --doc KEY=NAME:PATH ...] [--port N] [--state-dir DIR]`. When starting servers by hand, give **each manuscript its own `--state-dir` and port**, or pins get mixed.

**Long-running, one per manuscript:** `limn add <name> --manuscript <dir> ...` assigns ports, writes the config, enables `limn@<name>` and sets up `tailscale serve`. Then `limn list`, `limn status <name>`, `limn url <name>`. `limn snippet <name>` prints the block to paste into the paper repo's AGENTS.md so that agents find the instance. In a git repository it also prints this instance's claim entry; committing it to `.limn/claims.json` keeps other instances off these documents. Operator guide: [instances.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/instances.md).

**Which document to give:**

- `--main` takes a top-level LaTeX or Typst file (`--main main.typ`). For a nested `.tex`, use `--doc 'main=Manuscript:.::sub/main.tex'` to keep the original manuscript root. For a nested LaTeX main with another suffix, give its containing folder as `--manuscript` and its filename as `--main`.
- `--doc` (repeatable) serves several documents from one paper repo on one address. `limn doc add` takes the same paths: `limn doc add <name> --doc '<key>=<name>:<path>'`. The path decides the kind:

| Path | Document |
| --- | --- |
| `.tex` | LaTeX |
| `.typ` (`--doc paper=Paper:paper::src/main.typ`) | Typst |
| `.hwp`, `.hwpx`, `.docx` | HWP or Word: pins carry paragraph numbers (not for `--main`; an old `.doc` must be saved as `.docx` first) |
| `.pdf` | View-only |
| ending in `.limnmap.json` (lower case) | Figure document: Limn imports the PDF its element map names |
| `.md` | Markdown: the viewer draws its source, with no build (not for `--main`) |
| A plain-text or source-code file whose suffix is on a closed list of 48 (`.txt`, `.py`, `.json`, `.yaml`, `.toml`, `.bib`, `.sh`, `.js`, … in any case; never `.typ`, `.ipynb`, `.env`, `.pem`, `.key` or a file without a suffix) | Text: the viewer shows its lines as they are, with no build |

**Figures whose renders are not committed:** an operator gives the figure document one build command, an executable file of the manuscript tree that writes the PDF and the map ([build-sync.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/build-sync.md) §그림 문서의 빌드 명령).

- One-off: `--doc-build <key>=<path>` (relative to `--manuscript`).
- On an instance: `limn doc add <name> --doc '<key>=<name>:<folder>::<map>' --build <path> --restart` (with the command, the map need not exist yet: a fresh clone renders on the first build), and `limn doc build <name> <key> <path> --restart` to change it.

Other arguments (`--git-pull`, `--label`, `--accent`, …): `limn serve --help` and [operations.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/operations.md).

## 4. Expose: hard rules

| Item | Rule |
| --- | --- |
| Binding | `127.0.0.1` (the default). Never `0.0.0.0`; only an operator runs `--bind` behind an authenticating proxy |
| Exposure | `tailscale serve` only. Never `tailscale funnel` (public internet) |
| Before announcing the address | A `curl` from inside the tailnet returns `200`, and `tailscale serve status` shows tailnet only |
| Host / Origin check | Unknown `Host` or cross-origin `Origin` gets `403`. `--no-origin-check` is an escape hatch only |
| Authentication | The tailnet is the boundary (`--auth tailscale`, the default); agents use `limn token create`. To restrict, `--members-only` / `--allow <login>,…` and `limn member` roles. An owner may switch an instance to managed access, after which `people.json` alone admits people and the owner manages members from the viewer (`GET /api/access` and the member POSTs are owner-only; `--allow` and `--members-only` are then ignored) |
| Shutdown | `tailscale serve --https=<port> off`; an instance: `limn remove <name>` (deletes its configuration, keeps its state) |

General guidance on serving results to a user may allow other bindings; Limn is the exception and is fixed to `127.0.0.1` + `tailscale serve` ([operations.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/operations.md) §보안 제약).

**When the address cannot be opened.** `limn add` or `limn start` stops with `Access denied: serve config denied` when this account may not change Tailscale Serve on this machine. Tell the person that an administrator can allow it once per machine: install Limn in the administrator's own account, run `limn tailnet-setup` there and follow what it prints. The accounts of the group it names can then publish any server they run, so the administrator chooses the group. `limn start <name>` opens the instance after that. Do not run `sudo` yourself, and do not pass on the error's advice to run `tailscale set --operator`: it takes the role from the account that has it. When the tailnet has no HTTPS certificates, the command prints Tailscale's text with the address where a person turns them on, and may wait there without a time limit. Do not wait with it: give the person that text, and run `limn start <name>` once they are on. When the address is set already, the command prints a warning instead, which says where they are turned on: pass that on. When it stops because another account has the local port, the instance is off: `limn remove <name>`, then `limn add` it again with the same options to get another port pair. If `.limn/claims.json` still claims the document for the old address, `limn add` refuses it: ask the owner, then change that `url` to a free tailnet port and add the instance with `--ts-port <that port>`.

**Who shows up as a person.** Opening the viewer does not register new readers; a person is recorded only after a real authorized changing POST. A reader with no stored record or pin participation is absent from people and mention candidates; the owner must explicitly register viewers with `limn member add`.
