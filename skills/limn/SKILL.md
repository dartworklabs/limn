---
name: limn
description: "Work with Limn (림), a browser viewer for manuscripts: LaTeX and Typst papers, PDFs, Word and Hangul (HWP) documents, figures drawn by code, Markdown. A person marks a spot on the page and writes a note, and the agent gets it as a pin: a source file, its lines and the request. Use it when the user wants to open or see a manuscript in the browser or on a phone, mark up or comment on a PDF, go through a paper with a co-author or an advisor, or point at a spot instead of pasting a screenshot; when they name Limn or 림, give a Limn URL, or say that its address does not open; when they ask about pins (\"check the pins\", \"핀 확인해줘\"); and at the start of a session in a paper repository whose AGENTS.md points to a Limn instance."
---

<!-- validate-skill: ignore W005 reason="every remaining section applies to each pin pass; splitting it further would make every pass read a second file" -->

# Limn

Limn (림, "to depict clearly") shows the manuscript PDF in a browser. A person drags over a region; SyncTeX or the Typst compiler maps it back to a `.tex` or `.typ` line range; Limn stores it with a note as a **pin** (a TODO with a location attached). Instead of a screenshot the agent receives one line such as `sections/method.tex L493-L501` and reads and edits the source directly. Co-authors on the same tailnet leave pins through the same address, and Limn records who left each one.

When you already know the file and line of a change, just edit; a pin adds nothing.

## Start from what the user says

| The user says something like | What to do |
| --- | --- |
| "Open this paper", "show me this PDF in the browser", "I want to mark things on it", "…on my phone", "…together with my advisor" | Read [references/serving.md](references/serving.md), run `limn doctor <folder or file>` and follow the `Next` it prints |
| "Check the pins", "process the pins", "I left comments" | §Processing pins. If you have no address, `limn doctor <manuscript folder>` prints it under `Open now` |
| "It doesn't open", "the page is old", "it says I have no access" | Read [references/troubleshooting.md](references/troubleshooting.md), then run `limn doctor <manuscript folder>` |
| "What is this?", "let me try it first" | `limn demo` opens a sample with pins on this computer; it needs no manuscript and no TeX |

`limn doctor` changes nothing. It finds the main file, the missing tools and any server that has the document open already, and prints commands that fit this machine. Run them as printed instead of putting one together yourself: they are complete, down to the Tailscale login this machine is signed in with. Someone who asks for their phone has asked for the command that `Next` prints for other devices: it lets in that login alone, so run it and say which login the phone needs. If the phone uses another one, `limn member add <name> <login>` lets it in afterwards. On a machine that several people share, that login can be someone else's: ask the user whether it is theirs before you run the command.

Ask the user only what no command can tell you, such as which of two papers they mean or who else should see it. Answer in the language they write in.

## Which file to read

This file covers signing in, the prohibitions and processing ordinary pins. **Read the matching file below before you act on what it names**; each holds rules that are not repeated here. If you read this from `limn skill` without the folder at hand, `limn skill references/<name>.md` prints one.

| When | Read |
| --- | --- |
| A pin is marked `제안 수정` | [references/suggested-edits.md](references/suggested-edits.md) |
| A pin is marked `판정 <낱말>` or `#N로 대체됨`, or its document has verdict words (`verdicts` in `GET <base>/api/docs`) and its repository uses a first-word rule | [references/verdict-pins.md](references/verdict-pins.md) |
| `pins.md` has a `번역 짝:` line, or the user asks about a translation pair | [references/translation-pairs.md](references/translation-pairs.md) |
| A subsection title ends with `— 그림(요소 지도)`, a manuscript pin's range is `env:figure` or `env:figure*`, or a request came from a design tool's comments | [references/figure-pins.md](references/figure-pins.md) |
| A figure repository should write the PDF and element map of a figure document, or a figure document does not appear or change | [references/figure-map.md](references/figure-map.md) |
| A subsection title ends with `— Markdown(쪽 없음)` or `— 텍스트(쪽 없음)` | [references/markdown-text-pins.md](references/markdown-text-pins.md) |
| A subsection title ends with `— 번호는 문단 번호` (a `.hwp`, `.hwpx` or `.docx` file) | [references/hwp-word-pins.md](references/hwp-word-pins.md) |
| The user asks you to keep watching for pins | [references/watching.md](references/watching.md) |
| The user wants a manuscript opened, shared or closed, or Limn installed | [references/serving.md](references/serving.md) |
| An address does not open, a build fails or access is refused | [references/troubleshooting.md](references/troubleshooting.md) |
| The user asks you to make a pin, or you need a request this file does not show | [references/api.md](references/api.md) |

## Terms

| Term | Meaning |
| --- | --- |
| **instance** | One served manuscript: a name, a local port and a tailnet port, a state directory. A long-running instance is the systemd user unit `limn@<name>`. |
| **pin** | A place in the output (a picked region mapped to a file and line range) + a request or question (the note) + its conversation (the thread). |
| **`pins.md`** | The agent work list: a Markdown table of open pins that Limn rewrites as pins change. |
| **open pin** | A pin that is neither closed nor dropped. Only open pins appear in the main table. |
| **awaiting review** | A pin an agent has closed; a human must confirm it. Listed under `## 검토 대기` at the bottom of `pins.md`. |
| **assignee** | Who a pin is for: `agent` (the default) or a person. |
| **claim** | A short-lived "in progress" marker with an estimate. |
| **view-only document** | A PDF served without sources (e.g. reviewer comments). Its pins have a page and region, but no line numbers. |

`pins.md` prints Korean literals. They are quoted verbatim here with an English gloss; match them as written.

## Agent contract

### Base URL

`<base>` is `https://<host>.<tailnet>.ts.net:<ts_port>` when you reach the instance remotely, and `http://127.0.0.1:<port>` on the machine that runs the server. `GET <base>/api/version` returns `{"name":"limn","version":...}`; use it to confirm that the address is a Limn instance. When nobody gave you an address, look in the paper repository's `AGENTS.md`, then run `limn doctor <manuscript folder>` on the machine that holds the manuscript. If neither has one, ask the user.

**A home serves many papers from one address**, each at `<address>/p/<id>/`, and for a paper there `<base>` is `<address>/p/<id>`. Everything in this file then works as written: `<base>/pins.md`, `<base>/api/pins` and so on. `limn connect --list` prints the homes this computer is connected to, one a line: the address, a tab, and the token file. When nobody gave you an address and there is a home, find the paper of the repository you are in:

```bash
git remote get-url origin
curl -s --noproxy '*' -H "Authorization: Bearer $(cat <token file>)" <address>/api/papers
```

Take the entry of `papers` whose `repository` (`owner/name`) is the GitHub repository of `origin`, and add its `url` (`/p/<id>/`) to the address. When several entries have that repository, `main`, the path of the main file within it, tells them apart; when it does not settle which one the user means, ask. `state` other than `ready` means that the paper has no PDF yet. To connect an agent, the user opens the home and presses [에이전트 연결] (Connect agent): the text shown there has the agent read `<home>/setup` and connect itself over MCP, and the `limn connect` command with a one-time code is under "다른 방법" (Other ways).

If your tools include Limn's own (`list_papers`, `list_pins`, `read_pin`, `claim_pin`, `reply_to_pin`, `close_pin`, from `limn mcp`), you may use them instead of `curl` for a home. The rules of this file hold for them too; what they do not offer, such as `unclaim` or a rebuild, goes through the HTTP API.

### Authentication

Send an API token with every request. Where the token comes from depends on where you run:

- **On the machine that serves the instance**, read it from the instance's token file at each request: `curl --noproxy '*' -H "Authorization: Bearer $(cat ~/.config/limn/<instance>.token)" ...`. Without `--noproxy '*'`, a shell that sets `http_proxy` sends the request, token included, to that proxy. The user writes that file once with `limn token create <instance> --save` (mode `0600`). Never print the file, echo the token, or copy it into a repository. When `pins.md`'s authentication line names a token file, use that path. If the file is missing, ask the user to run the command.
- **From another machine**, use the token the user created with `limn token create <instance>` (it is shown only then) and gave you: keep it in `LIMN_TOKEN` and send `curl -H "Authorization: Bearer $LIMN_TOKEN" ...`, never in a repository.

- **For a paper of a home**, on any computer, read the token file that `limn connect --list` names for its address, in the same way: `curl --noproxy '*' -H "Authorization: Bearer $(cat <token file>)" ...`. One token is good for every paper of that home. Send it to that address only, and never print it. On `401` ask the user to connect again.

The examples below send `$LIMN_TOKEN`; with a token file send its header instead, with `--noproxy '*'`. Use the same header for the requester check and for every write.

A token makes you the agent (`agent:<name>`), wherever you connect from. If you get `401` or `403`, ask the user for a token. Without one:

- A headerless request to `127.0.0.1` is still treated as the agent on most instances, but that is deprecated and may be off (`401`).
- **Through the tailnet address a token is required** unless your machine is signed in to the tailnet as a person: a request without a token or a person's identity (a tagged device, a CI runner) is refused with `403`, or `401` when the instance has the loopback agent off. Only an instance that runs `--tailnet-agent` with no allow list and no managed access takes such a request, as the headerless loopback agent.

**Wherever you run, check who you are recorded as before your first write, a claim included.** Read the `요청자:` (requester) line in the header of `GET <base>/pins.md`, fetched with the same authentication you will write with; on the server machine too, because the disk copy has no requester (`요청자: 없음(디스크 사본)`). The line gives your name, login, role and identity source:

| Source | You are |
| --- | --- |
| `토큰` (token), `헤더 없는 루프백` (headerless loopback, named `로컬/에이전트`) | The agent |
| `테일넷 헤더` (tailnet header), `프록시 헤더` (proxy header), `로컬 소유자` (local owner: a headerless request to an `--auth local` instance) | **Recorded as that person** |

**Recorded as a person.** The identity belongs to the account the machine is signed in with, not to whoever is at it. If that person is not the user you work for (for example a shared machine signed in as someone else), write nothing, claims included, and ask the user for a token. If that person is the user you work for, you may write, but keep the state explicit in every request, because the server applies the rules for people: send `"review": true` on every close (without it the pin can be marked done at once, unless that person's role is `agent`), and `"reopen": false` on every reply (without it a reply to a pin awaiting review or done can reopen it).

Details: [api.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md) §인증, §pins.md 요청자 줄.

### What you read

- `pins.md`: `curl -s -H "Authorization: Bearer $LIMN_TOKEN" <base>/pins.md`, or the file `<state_dir>/pins.md` on the server machine.
- `GET <base>/api/pins`: open pins as JSON, with saved line numbers and each pin's saved `rev`. `file` is the absolute path valid on the server machine now; `rel_path` is the path relative to the manuscript folder, as in the `pins.md` location column: use it to open the file in your own checkout. `GET <base>/api/pins/<id>` returns one pin with its whole thread.

**Positions lag behind an edit.** GET returns saved positions and revisions and never writes state. After a manuscript edit, GET positions and both HTTP and disk `pins.md` can lag by the independent check interval (2 seconds) plus the maintenance pass time, normally a few seconds (longer if maintenance is slow or fails). Re-read the source before editing lines.

### What you must not do

- **Never confirm.** `POST <base>/api/pins/<id>/confirm` is for an authorized person reviewing the result. Requests with an agent identity are refused with `403`.
- Do not process, unless the user explicitly asks for that pin: pins in `## 검토 대기`, or pins whose number cell shows `→ @이름` ("→ @name", assigned to a person).
- Do not edit the manuscript for a question pin unless the question implies an edit.
- Do not process pins from a different repository (step 1).
- Do not call `/api/clear`: it wipes unprocessed pins too, only the owner may call it, and it refuses agents with `403`. Close pins one by one.
- Never create a verdict pin, never change its verdict or place, and never delete or restore one. A verdict is a person's decision.
- Do not send `"reopen": true` on a reply, or switch a translation pair's link, unless the user asks.

## Processing pins

1. **Read.** Fetch `pins.md`, and before the first claim check the `요청자:` line once (§Authentication).
   - **Check the repository (mandatory).** If the header line `논문: <label> · 저장소: <url>` (paper: … · repository: …) is present, compare `<url>` with `git remote get-url origin` in your checkout, leaving out the user info of your URL, `user@` or `user:password@` (Limn never shows it; an ssh user name such as `git@` stays). If they differ, these are another paper's pins: do not process them; stop and report. This is the safeguard when several instances run at once.
   - The table is `| # | 쪽 | 위치 | 범위 | 메모 |` (# · page · location · range · note). `위치` (location) is a path relative to `--manuscript` plus `L<lo>-L<hi>`.
   - **Several documents**: pins are grouped in subsections `## <document name> · \`<key>\` · \`<path>\`` (manuscript, response letter, cover letter, …). Pin numbers are unique across documents. A title's ending tells the kind of document; §Which file to read names the file for figure, Markdown, text, HWP and Word documents.
   - **View-only documents** (`— 보기 전용 PDF(줄 번호 없음)`, "view-only PDF (no line numbers)") have no lines. The location cell reads `쪽 N, 영역 …` (page N, region …), and the `«…»` before the note is the text inside that region. Use the page, region text and note to find the place to edit in the source, such as a LaTeX or Typst manuscript. Leave the pin open and report it if the location remains unclear.
   - **Typst documents**: follow line pins with `via: "typst"` as usual. For a region pin, inspect the PDF and quote before choosing a file. The viewer hides the changes tab for Typst: review the source change in the PR and the published PDF.
   - **HWP and Word documents**: `L<lo>-L<hi>` are paragraph numbers, not lines. Never open such a file as text; read and edit it with `limn para`.
2. **Match the base commit.** If there is a line `기준: <head> · 빌드 <built_at>` (base: … · built …) — in the header for a single document, per subsection for several — and you work in a different checkout, first check that `git rev-parse --short HEAD` matches `<head>`. For a figure document or a view-only PDF the line reads `기준: <head> · 그림 <built_at>` (base: … · figure …); the check is the same.
3. **Decide the scope.**
   - Use the user's requested pins and documents as the scope. An unqualified request covers pins open at the first read, regardless of who left them.
   - **Skip** pins in `## 검토 대기` (awaiting review) and pins marked `→ @이름` (person-assigned) unless the user explicitly asks for the pin.
   - **Skip** pins marked `처리 중(<이름>, …)` ("in progress") unless this session already holds the claim. Coordinate any handoff with the current worker before proceeding. The displayed claim name can be shared by other sessions.
   - **An older verdict pin has no marker.** If the document repository's rules read a note's first word as a verdict, look up the document's words (`verdicts` in `GET <base>/api/docs`) and treat a note that starts with one as a verdict pin.
   - Read the other markers of the number cell in §Markers in the number column.
4. **Claim just in time.** Always claim only that pin, right before you edit it. Never claim several pins at once: pins you have not touched yet get locked and others cannot take them. The one exception is the verdict pins of one target.

   ```bash
   curl -s -X POST -H "Authorization: Bearer $LIMN_TOKEN" <base>/api/pins/<id>/claim -H 'Content-Type: application/json' -d '{"eta_min": 10, "base_rev": 6}'
   ```

   Put your estimate in minutes in `eta_min`; the viewer shows when the work is due.

   | Edit | `eta_min` |
   | --- | --- |
   | Typo or single word | 5 |
   | One sentence | 5–10 |
   | Rewrite a paragraph | 10–20 |
   | Restructure / several places | 20–40 |
   | Needs a rebuild to check | +5 on top |

   - Read the pin immediately before claiming. Start from an open pin with no active claim, and send that read's `rev` as `base_rev` (the example uses 6). On `409 claimed`, or `409 done` (closed meanwhile), skip the pin. On `409 conflict`, use the latest pin to decide whether it is still eligible. After acquiring it, check the pin and its thread with `GET <base>/api/pins/<id>` and keep the details you are working from.
   - Renew with a new estimate only if this session acquired the claim and still holds it. The server treats requests from the same token as one identity, so a renewal cannot tell two sessions apart. Assign workers separate pins or use distinct token names before working in parallel.
   - The marker expires after `ttl_min` (default: twice the estimate, clamped to 30–120 minutes, or 120 minutes without an estimate).
   - `close` and `drop` clear the claim. Use `POST <base>/api/pins/<id>/unclaim` when giving up or handing over a claim that still belongs to your session.
5. **Edit.** Read `L<lo>-L<hi>` to see the context and edit as the note asks. When the note says "this" and the range holds several candidates (a cell of a table, one term of an equation), the pin from step 4 tells which one the person marked: `quote` is the marked text, and `page` with `frac` (left, top, width and height as fractions of the page) is the marked region of the PDF the pin was made on. A region pin has no `quote`: look at that region in the PDF. If two readings remain, ask in a reply and leave the pin open. If an earlier edit may have shifted lines, re-read the source to verify the location. If the location is gone (file deleted, section moved) or the context does not match the note, do not close; report it.
   - **Read a suggested text before you apply it.** Its numbers, units and directions (rose, fell, higher, less) have to agree with one another and with the lines around it. When they do not, do not apply it: ask in a reply and leave the pin open.
   - **Keep track of the lines you change for each pin**: step 7 sends them as `changes`.
   - **Commit before you close.** [변경 보기] finds a change by the commit in `ref`; without one it shows the person an older commit instead. When the manuscript is in a git repository, commit what you changed for the pins and nothing else: name your files (`git commit -m "…" -- <files>`, after `git add` for a new file), because the person may have unfinished edits of their own there. Follow the repository's way of working (a branch, a PR) when it has one; otherwise commit on the current branch. **Push it when Limn serves the manuscript from a remote**, which it does when `sync.state` of `GET <base>/api/meta` is anything but `disabled`: people see only what was pushed to the branch Limn follows, so a pin closed without a push shows them nothing. Push to that branch, or to the branch of your PR, and never with `--force`. When `sync.state` is `disabled`, do not push unless you were asked to. One commit for each pin helps but is not required; a PR may be squash-merged as usual. Leave the commit out only when the user or the repository's rules say so, and then say in the report that nothing is committed.
6. **Check the served PDF** after editing a LaTeX (`"tex"`), Typst (`"typst"`), HWP (`"hwp"`) or Word (`"word"`) manuscript, once the change has reached the folder Limn serves. If you close from another checkout before it gets there, say in the report that the live version is not verified yet (step 8). If necessary, run `POST <base>/api/rebuild?async=1&doc=<key>`, check `GET <base>/api/build?doc=<key>`, and verify the served PDF corresponds to the change. Omit `doc` for a single document. A manuscript identical to the build on screen ends at once with `unchanged: true`; add `&force=1` to rebuild from scratch (after changing a file only a shell-escape program reads). Keep the pin open if the manuscript rebuild fails. View-only PDFs, Markdown and text documents and figures without a configured build command return `400` on rebuild. For figures with such a command, normal synchronization or a close with `ref` can trigger the command.
   - **`409` with `"busy": true`** means a build is running, which may have started before your push. Wait until `state` is no longer `running`, then compare the commits as below, and ask for a rebuild again if yours is not in it.
   - **The PDF holds your change when `state` is `ok` and `head` is your commit or a later one**: `git fetch`, then `git merge-base --is-ancestor <your commit> <head>` exits with 0. `ok` alone is not enough: it can be the build of an earlier commit. With several agents at work `head` is often another agent's later commit. `ok_errors` is a PDF made in spite of LaTeX errors: read `errors`, and repair what your edit broke before you close.
7. **Close.** A pin closed by an agent does not become done; it goes to **awaiting review**. When a human clicks [확인] (confirm) in the viewer it is done. When a human writes what is wrong in [답글] (reply), that reply becomes the reason for reopening and the pin returns to the open table (`다시 열림`). A reply that @tags a person is a conversation between people: the state stays, and you still do not process pins awaiting review.
   - **Edit-request pin**: close it with what you changed (`reply`, ≤500 chars), the reference `ref` = `PR #<number> (<commit hash>)`, or the hash alone when there is no PR (≤80 chars), and **`changes`**. The viewer's [변경 보기] (view changes) uses the hash in `ref` to find the commit. If the PR is squash-merged and you close after the merge, the hash is the merged commit on `main`.
   - **Always send `changes`**: `[{"file": "<path as in the location column>", "lo": <first line>, "hi": <last line>}, …]` — the lines you changed **for this pin**, numbered as in the commit `ref` names (after a squash merge: the merged `main`). Up to 50 ranges; a file outside the manuscript folder, a non-integer line or `lo > hi` is a `400` and nothing changes. This is what lets the viewer show each pin only its own hunks when one commit fixes several pins; without it the server can only infer them from the pin's own range, and a fix placed next to the pinned lines is then shown as the whole commit.
   - **Question pin**: do not edit the manuscript (only if the question implies an edit). Post the answer as a reply (`text`, ≤1000 chars). The reply raises `rev`, so read the pin again, then close with a one-line `reply`: the list of pins awaiting review shows only that line. When neither the manuscript nor the repository holds the answer, say so in the reply and leave the pin open.
   - **Allow a slow close.** A close into review with a `ref` on a figure or view-only PDF document can wait up to 30 seconds for the pull and import, and a configured figure build adds up to the instance's build timeout. Give the request that long before you treat its response as lost.
   - **Before closing or replying**, re-read `GET <base>/api/pins/<id>` and check that the request (including location and suggestion), thread, open or review state, assignee and claim still support the intended action. If the pin was reopened, edited, reassigned or taken over during the work, reassess the current request before acting. Use the thread from your answer as the baseline when closing a question. Send the checked `rev` as `base_rev` on `/close` and when renewing a claim. If a supported server answers `409 conflict`, read the returned pin and recheck the request and ownership before doing anything else. Older servers may ignore `base_rev`, so always do the preflight read.
   - **If the response is lost**, re-read that same endpoint. For a close, look for a new `ev: "close"` entry from your identity with the expected reply and reference. For a reply, look for a new entry with your identity and text. Check entries against the thread read before sending. If applied, report the current state, including any later reopening. If missing, retry only after establishing the earlier request finished without applying and the same request, thread, state and ownership still hold. If the result is ambiguous or a retry fails, stop that pin and report it. Closing an already closed pin changes nothing while it remains closed, but a timeout can leave a close in flight: a delayed close can close work that someone has reopened, and replaying a reply can add a duplicate.
   - The example shows `"review": true` and `"reopen": false`. They are required when you are recorded as a person (§Authentication) and harmless with a token.

   ```bash
   curl -s -X POST -H "Authorization: Bearer $LIMN_TOKEN" <base>/api/pins/3/close \
     -H 'Content-Type: application/json' \
     -d '{"reply": "Retitled the section to …", "ref": "PR #227 (abc1234)", "changes": [{"file": "main.tex", "lo": 12, "hi": 14}], "review": true, "base_rev": 7}'
   curl -s -X POST -H "Authorization: Bearer $LIMN_TOKEN" <base>/api/pins/4/reply \
     -H 'Content-Type: application/json' \
     -d '{"text": "The interval is the 95% confidence interval; if it contains 0 the effect is not significant.", "reopen": false}'
   ```

8. **Verify and report.** Read the pin table again and apply the same scope and exclusions. End the pass when no eligible pin remains or every remaining candidate has a blocker. Report the total open, the number still actionable within scope, and counts excluded by scope, active claim, person assignment and blockers. List requested pins that are missing or awaiting review. For each result, state what you changed and whether the live version was verified, the pin awaits human review, or a new figure still awaits publication. A pin can await review while its updated figure is still pending.

**Changing a pin itself.** To edit a pin's note or range, send the `rev` from `GET <base>/api/pins` as `base_rev` to `/edit`. On `409 conflict`, use the latest `pin` to confirm the edit still applies before resending. To only append, use `note_append` (no `base_rev` needed).

**Request format.** Send each JSON key, query parameter and security header once, and percent-encode non-ASCII URL text (a Korean file name in `file=`, say) as UTF-8; anything else is rejected.

**Errors.** Every error response is `{"error": "<Korean text>", "reason": "<code>"}`. Branch on `reason`, a stable snake_case code (`viewer_only`, `conflict`, `pin_not_found`, …); the text is for people. The codes are listed in [api.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md) §오류 응답. One failure is no error response: claiming, closing, replying to, reopening or dropping a number that no pin has answers `200` with `"ok": false`, and nothing happened. Check `ok`; then look for the pin's number again.

## Markers in the number column

After the number, the number cell carries short plain-word markers joined by ` · `. Example: `7 · #6 범위 안 · 처리 중(에이전트 B, 약 10분)`.

| Marker | Meaning | What to do |
| --- | --- | --- |
| `#N 범위 안` | Lies entirely inside pin `#N`'s range ("inside #N") | Fix together and close both when both are in scope and eligible |
| `#N과 같은 범위` | Same line range as `#N` (the same place picked twice) | Fix together and close both when both are in scope and eligible |
| `#N과 일부 겹침` | Partially overlaps `#N` | For reference only; they may be processed separately |
| `처리 중(<이름>, 약 N분)` | A valid claim is present ("in progress (<name>, about N min)"; `예상 초과` means past the estimate) | Skip unless this session acquired it |
| `수정됨` | The note or range was edited after saving ("edited") | — |
| `위치 잃음` | The location was lost ("stale"): the text is no longer in the file, or the file itself is gone | If you have just edited that range yourself, check the source and you may close it. Otherwise do not close by guessing; report it |
| `요소 잃음` | The figure pin's element is no longer in the figure's current map ("element lost": a re-render gave it another id or removed it) | Do not close by guessing; report it |
| `번역 짝` | The pin's document is in a linked translation pair and the pin has a place in the other document ("translation pair"); after the other markers, before the suggested-edit marker | Read its row under `## 번역 짝` and follow `references/translation-pairs.md` |
| `제안 수정` | The author wrote the exact replacement text ("suggested edit"), and the lines still read as its base | Follow `references/suggested-edits.md`: check for obvious errors before applying, and ask when the meaning is at stake |
| `제안 수정(원문 바뀜)` | The lines no longer read as the suggestion's base ("source changed") | Do not apply it; reply and leave the pin open |
| `제안 수정(확인 불가)` | The suggestion cannot be checked against the source ("cannot verify": the place is lost or the file cannot be read) | Do not apply it; reply and leave the pin open |
| `판정 <낱말>` | A person picked one of the document's verdict words ("verdict <word>"); always right after the number. Without a note the note cell reads `(판정만)` | Follow `references/verdict-pins.md`: the document repository's rules say what it carries out |
| `판정 <낱말>(쪽 전체)` | The verdict's target is the whole page ("whole page") | As above; the target is that page's figure (`el.id`) or that page |
| `#N로 대체됨` | The server says a newer explicit verdict `#N` exists for the same target ("replaced by #N"; `superseded_by`); `#N` may not be the current verdict; right after the verdict marker | Do not carry it out; close it only as `references/verdict-pins.md` says. Without the marker a pin is not necessarily current |
| `«…»` | Quote of what the person marked, as the page shows it (≤60 chars, `…` if truncated); on a figure pin, the element's name | It says which word, number or cell in those lines the note means (step 5). The source can write it differently (markup, math): find it there, and never paste the quote over the source |
| `[<작성자>]` | Author name in front of the note, when there are two or more authors | Not an assignment rule; for reports and `reply` only |
| `질문` | A question pin ("question"), not a place to edit | Answer with a reply and close (edit the manuscript only if the question implies it) |
| `다시 열림` | Sent back from review ("reopened"), usually by a person's reply | Edit again per `[스레드 N건] 다시 연 이유(…)` ("reason for reopening") in the note cell |
| `→ @이름` | Assigned to a person (an old pin without an assignee is a question addressed to a person) | Skip unless the user explicitly asks |
| `참고 @이름` | Notify-only @tag ("FYI @name"); the assignee is still the agent | Process as usual |

## Related

If your runtime has a manuscript-editing skill, apply its editing discipline when closing pins with edits; for a broken LaTeX build, use its build-fixing guidance.
