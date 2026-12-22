# Verdict pins

A pin whose number cell starts with `판정 <낱말>` ("verdict <word>") is one a person made by picking one of its document's verdict words ([api.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md) §판정 핀 (`verdict`)). With `판정 <낱말>(쪽 전체)` ("whole page") the target is the whole page: on a figure document the figure of that page, on a view-only PDF the page itself. `(판정만)` ("verdict only") in the note cell means there is no note. The authority is `verdict` (the word's `key`) in `GET <base>/api/pins/<id>`; a document's words are its entry's `verdicts.choices[].key` in `GET <base>/api/docs`.

A verdict is a person's decision. **Never create a verdict pin** (`verdict` on `POST <base>/api/pin` answers an agent `403 verdict_human`), **never change its verdict or place** (`/edit` answers `400 verdict_fixed`), and **never delete or restore one** (`/drop` and `/restore` answer `403 verdict_human`: deleting the newest verdict would make an older one current again). An earlier verdict you did not run is closed with a reply, not deleted.

## Steps

1. **A verdict pin takes one of two forms.** (a) A pin with a JSON `verdict`. (b) If the document's repository uses a first-word rule: a pin without `verdict` whose note's first word is one of that document's verdict words (an older verdict pin). When one pin has both, `verdict` wins; if the note's first word differs from it, say so in a reply. Ordering (step 4) and one at a time (step 5) count both forms together.
2. **What a verdict carries out is the document repository's rule.** Limn does not know what a word means.
3. **Resolve the target.** Name a target by the **target ID** its repository defines: a value unique in the repository that does not change across renders and builds. The repository's rules say how to get it (for example, on a figure document the figure id `el.path[0]`, in a LaTeX catalog the item id).
   - A figure pin's figure id is `el.path[0]` (`el.id` is the picked element and may not be the figure). For a whole-page target it is that figure (`el.id`) or that page.
   - A LaTeX pin's lines, which a person picked, are resolved to an item by the repository's rules.
   - If a pin does not resolve to exactly one target, do not guess: ask in a reply and leave it open. If a PDF page target is `est` (the PDF changed), do not guess.
4. **Order: only the newest verdict of a target counts.** From `GET <base>/api/pins?all=1`, collect every verdict pin that resolves to the same target (first-word verdict pins too).
   - **A closed pin's target** comes from the `대상: <target ID>` ("target: …") line of its close reply. Without that line (a pin a person closed, an older pin), resolve it from the stored evidence: `el.path[0]` for a figure pin, the stored `file`, `lo`, `hi` and `anchor` for a line pin, `page` and `pdf_build` for a PDF pin.
   - **If a verdict pin numbered higher than this one may concern the same target and cannot be resolved**, do not carry out anything for that target: ask in a reply on the pin you meant to carry out, and do not close it.
   - **If the highest-numbered pin is open**, carry out that one only. **If it is closed**, carry out nothing.
   - **Close each lower-numbered open verdict pin** with the reply `#N 판정이 앞섭니다` ("verdict #N comes first"), except the person-assigned and in-progress pins of step 5.
5. **One at a time.** Among the open verdict pins of one target, a pin assigned to a person (`→ @이름`) or in progress by someone else (`처리 중(…)`) counts in the ordering only: do not claim it and do not close it.
   - If there is such a pin, stop work on that target and leave one reply saying why it waits, on one verdict pin of that target you may take (if there is none you may take, no reply).
   - Otherwise claim every open verdict pin of the target before you start. This is the one exception to "claim only that pin" (SKILL.md, step 4 of Processing pins): a claim guards a pin, not its target.
   - If the target already matches the verdict before you act, change nothing and close with a reply.
   - Right before you push a commit or merge a pull request, redo step 4. If a higher-numbered verdict pin appeared, or the pin you were carrying out was deleted, do not push: start over.
6. **Close.** Close with `changes` and `ref` as usual, and make the first line of `reply` `대상: <target ID>`.

## The server's shortcut: `superseded_by`

A verdict pin in `GET <base>/api/pins` or `GET <base>/api/pins/<id>` that has `superseded_by` (shown as `#N로 대체됨`, "replaced by #N", in the number cell) is one the server read, from its stored place, as having a newer **explicit** verdict (a pin with a JSON `verdict`) `#N` on the same target. Do not carry it out. The field does not decide what to carry out; step 4 does:

- **`#N` is not necessarily the current verdict.** The server does not read memos, so it does not count an older-form verdict pin (step 1 (b)), and it does not know pins the repository's rules resolve to the same target. With explicit `#1`, `#2` and an older-form `#3`, the server puts `superseded_by: 2` on `#1` only, while step 4 picks `#3`.
- **A missing field does not mean the pin is current.** Count a verdict pin without it by the steps above.
- **To close such a pin**, still resolve the target (step 3) and make step 5's checks (a pin assigned to a person or in progress by someone else is not closed). Read `GET <base>/api/pins/<id>` again just before closing and check that `superseded_by` is unchanged, then close with the reply `#N 판정이 앞섭니다`. Name the higher older-form verdict instead when you know it; if a person deleted `#N`, this pin is a candidate again.
