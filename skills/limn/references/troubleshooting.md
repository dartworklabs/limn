# When Limn does not open or answer

Run `limn doctor <manuscript folder>` on the machine that serves the manuscript. `Open now` and `Next` settle most cases. For an instance, `limn status <name>` shows its unit, its addresses and the answer it gives, and `journalctl --user -u limn@<name> -n 50 --no-pager` its log. Change one thing at a time and open the address again after it.

## The address does not open

| What you find | What to do |
| --- | --- |
| `Open now` says that an instance is set up and does not run | `limn start <name>`. It waits until the server answers. Do not add a second instance: the pins are in this one |
| `Open now` says that the server runs, and the user opens a `127.0.0.1` address on another device | That address opens only on the machine that serves it. Give the address for other devices, or publish the document as [serving.md](serving.md) says |
| The address for other devices is there, and the phone does not open it | Tailscale has to run on the phone too, signed in to the account that the instance admits. Ask the user to check; you cannot see it |
| `Open now` says that tailscale does not lead to the address | `limn start <name>` sets it again |
| It was a `limn serve` that somebody started by hand | It ended with its terminal or a restart of the machine. Follow `Next`: the same command brings the same pins back |
| `limn start` fails | Read the log. The last lines name the reason, such as a document that another instance claims, or a manuscript folder that is gone |
| The repository's claims name another address | The document is served there. If that address does not answer, ask its owner; do not serve the document here |

## The page opens, but something is wrong

| What the user sees | What to do |
| --- | --- |
| "No access" or `403` in the browser | The server admits named people. Ask the owner whether to let this login in, then `limn member add <name> <login>` |
| They can read but cannot save a pin | Their role is `viewer`. An owner changes it: `limn member role <name> <login> editor` |
| The PDF is older than the source, or a build error | `curl -s <base>/api/build` has `state` and `errors`. In each, `line` is the line to change (`null`: not known), in the file that `msg` begins with (`sections/one.tex: ...`), or in the main file when it begins with none. An error in the manuscript is the manuscript's: show it to the user, and fix it when they ask. Then `POST <base>/api/rebuild?async=1` |
| No page at all, and `latexmk not found` in the log | `limn doctor` says what to install, or that Docker can stand in for TeX |
| Pins carry a page and a region but no lines | The document is a PDF without its sources. Open the `.tex` or `.typ` main file instead, if there is one |

`401` or `403` for your own requests is about your token: §Authentication of the skill's main file.

## The address cannot be published

`limn add` and `limn start` end with `Access denied: serve config denied` when this account may not change Tailscale Serve on this machine. Tell the person that an administrator can allow it once per machine: install Limn in the administrator's own account, run `limn tailnet-setup` there and follow what it prints. The accounts of the group it names can then publish any server they run, so the administrator chooses the group. `limn start <name>` opens the instance after that. Do not run `sudo` yourself, and do not pass on the error's advice to run `tailscale set --operator`: it takes the role from the account that has it.

When the tailnet has no HTTPS certificates, the command prints Tailscale's text with the address where a person turns them on, and may wait there without a time limit. Do not wait with it: give the person that text, and run `limn start <name>` once they are on. When the address is set already, the command prints a warning instead, which says where they are turned on: pass that on.

When it stops because another account has the local port, the instance is off: `limn remove <name>`, then `limn add` it again with the same options to get another port pair. If `.limn/claims.json` still claims the document for the old address, `limn add` refuses it: ask the owner, then change that `url` to a free tailnet port and add the instance with `--ts-port <that port>`.
