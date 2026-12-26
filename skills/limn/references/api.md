# HTTP API

Send each JSON key, query parameter and singleton security header once. Duplicate keys (including nested JSON), repeated query parameters, non-finite numbers and malformed encodings are rejected. Percent-encode non-ASCII URL text as UTF-8. Ordinary single-value requests are unchanged; see the [API contract](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md).

| Route | Meaning |
| --- | --- |
| `GET /api/version` | `{"name":"limn","version":...}` |
| `GET /pins.md` | The agent pin table (remote entry point) |
| `GET /api/pins` | Open pins as JSON (with `rev`). `?all=1` includes closed pins |
| `POST /api/pin?doc=<key>` | Make a pin. For lines: body `{"file", "lo", "hi", "note"}`; for a place on a page without lines: `{"page", "frac", "note"}`. Optional `suggest: {base, text}`. Returns the new `id`. An agent never sends `verdict` |
| `POST /api/pins/{id}/claim` | Mark in progress. Body `{"eta_min": 1..240, "ttl_min": 1..120, "base_rev": <rev>}` (all optional). Estimates and time-to-live values above the caps are clamped. A stale revision can return `409 conflict` |
| `POST /api/pins/{id}/unclaim` | Release the claim |
| `POST /api/pins/{id}/close` | Close. Body `{"reply", "ref", "changes", "review", "base_rev"}`; closed by an agent → awaiting review. `changes` (v0.3; optional for the server, always send it) = `[{file, lo, hi}]`, the lines changed for this pin, numbered as in the commit `ref` names |
| `POST /api/pins/{id}/reply` | Reply `{"text"}` (≤1000 chars). By default an agent's reply keeps the state; a person's reply on a closed pin may reopen it by rule. The response adds `reopened` and `state`. Optional `"reopen": true/false` overrides the rule |
| `GET /api/pins/{id}` | One pin with its whole thread (`pins.md` carries at most 3 thread entries), and a suggested edit's `suggest` with its `suggest_state` |
| `POST /api/pins/{id}/confirm` | Awaiting review → done (**humans only**). Optional `done_at` and `close_id` identify the reviewed close |
| `POST /api/pins/{id}/reopen` | Reopen (clears the old `reply`, `ref` and `changes`). Optional `reason` stays in the thread. A pin that is already open is returned unchanged and the `reason` is dropped; say it in a reply. Send the revision you intend to reopen as optional `base_rev`. On `409 conflict`, check the returned pin before trying again |
| `POST /api/pins/{id}/edit` | Edit note or range (`base_rev` required), or `note_append`. `suggest: {base, text}` sets a suggested edit on a LaTeX, Typst, Markdown or text line pin or a HWP or Word paragraph pin, `null` removes it. A verdict pin takes note-level edits only (anything else is `400 verdict_fixed`) |
| `POST /api/pins/{id}/drop` | Move a pin to the Trash. `/restore` brings it back within 30 days (permanent `/purge` is owner-only). Not a verdict pin: an agent gets `403 verdict_human` for both |
| `POST /api/rebuild?async=1` | Rebuild a LaTeX, Typst, HWP or Word PDF (`kind: "tex"`, `"typst"`, `"hwp"` or `"word"`; figure, view-only, Markdown and text documents answer `400`, except a figure document with a build command, which runs it); progress at `GET /api/build`. With several documents add `&doc=<key>` to both. A manuscript identical to the build on screen ends at once as `ok` with `unchanged: true`; add `&force=1` to rebuild from scratch (after changing a file only a shell-escape program reads) |
| `GET /api/docs` | Document list (key, name, kind `tex`/`typst`/`hwp`/`word`/`pdf`/`figure`/`markdown`/`text`, open pin count, build state). A document with verdict words adds `verdicts` (`verdicts_error` when its word file cannot be used) |
| `GET /api/meta?light=1` | Read-only state (`stale_build`, …). `&ev=<seq>` returns events addressed to you (for browser notifications) |
| `GET /api/pair?doc=<key>&offset=0&limit=200` | A translation pair's facts: `pair` (as on the document entry), `blocks`, and the list of paragraphs where the source moved ahead as `lag` rows (`why`, `level`, `source`, `translation`, `since`) with `lag_state`, `lag_n` and `lag_error`; `next_offset` is the next page's `offset` (`limit` 1–200) |
| `GET /api/pair-place?doc=<key>&file=<path>&lo=<n>&hi=<n>` | Where those lines of a document in a linked translation pair stand in the other document (`to.ranges`, `level`, `how`); `level: "none"` with a `reason` when there is no place |
| `POST /api/pair-link` | Switch a translation pair's link, body `{"doc": "<either key>", "linked": true\|false}`, only when the user asks. A document entry of `GET /api/docs` carries its pair as `pair` |

## Limn's handbook

The chapters of Limn's System Handbook hold the full contract. They are written in Korean.

| For | Open |
| --- | --- |
| All endpoints, request limits, edit/close/claim/overlap details, threads, awaiting review, @tags, events, pin schema, `pins.md` format | [api.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md) |
| Rebuild (sync and async), `--git-pull`, auto-sync, position estimate (`est`) | [build-sync.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/build-sync.md) |
| Architecture and invariants | [architecture.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/architecture.md) |
| The two reverse-mapping paths, range ladder, line realignment (`anchor`), storage safety, author attribution, several documents and view-only PDFs, known limits | [domain.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/domain.md) |
| Using the viewer, viewer states and UI rules | [viewer.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/viewer.md) |
| All server arguments, `--doc`, port avoidance, security details (why Host/Origin), systemd, `tailscale serve`, state files | [operations.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/operations.md) |
| Per-manuscript instances: `limn add`, config keys, ports, updates, removal | [instances.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/instances.md) |
