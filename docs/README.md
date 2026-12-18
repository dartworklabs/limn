# Reviewing a document in Limn

English · [한국어](README.ko.md)

A **pin** attaches a request or question to a spot in a document. Whoever makes the edit can see the passage you mean and reply in the same place.

- **Got a review link?** Open it in your browser and [leave your first pin](#your-first-pin). No installation needed.
- **Have a LaTeX manuscript?** [Install Limn](../README.md#install), then [run one server](../README.md#run-one-server) for your manuscript.
- **Just exploring?** [Try a short Markdown document](#try-limn-without-tex) on your own computer.

## Your first pin

1. **Pick a passage.** In a PDF, drag over it with the mouse. On a touchscreen, long-press a paragraph or turn on **Select** (the dashed square) and drag with one finger. In Markdown, click or tap the paragraph. In the [example below](#try-limn-without-tex), pick “The trip took 15.”
2. **Say what should change.** Check the highlighted passage and write a note such as “Please change 15 to 15 minutes.” For a question, choose **Question** in the panel. In the PDF pop-up, **Details** opens the panel.
3. **Save and check.** Choose **Save pin** in the panel or **Save** in the PDF pop-up. Select the numbered mark in the document to open your note. In the example, the pin points to line 3 of `notes.md`.

**Who makes the edit?** A pin records your request. You, a co-author or an agent can then edit the source file. If you fix it yourself, choose **Done** on the pin.

When an agent closes an edit request, look under **Awaiting review**. Check the revised passage or use **Changes** when available.

- Choose **Confirm** to move the pin to **Done**.
- If it still needs work, choose **Reply** and describe what remains. Check the hint below the box before sending. By default, a plain reply reopens the request. If you @mention a person, the pin stays closed.

## Try Limn without TeX

[Install Limn](../README.md#install) first. You can skip TeX and Poppler for this example. Use `--auth local` only on your own single-user computer. Paste this block into a macOS or Linux terminal.

```bash
demo=$(mktemp -d) &&
  mkdir "$demo/source" &&
  printf '%s\n' '# Results' '' 'The trip took 15.' > "$demo/source/notes.md" &&
  printf '%s\n' "$demo" &&
  limn serve --manuscript "$demo/source" --doc 'notes=Notes:notes.md' \
    --state-dir "$demo/state" --auth local
```

Leave the terminal open. In a browser on the same computer, open the URL next to `address` and [pin the sentence under “Results”](#your-first-pin).

Press **Ctrl+C** in the terminal to stop. Your document stays in `source/` and your pins in `state/` until the temporary folder printed at startup is removed.

To resume in the same terminal, rerun just the last two lines starting with `limn serve`. Running the whole block starts fresh.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| You can read but can't save a pin | If the panel says **View-only access**, ask the owner for [edit access](handbook/instances.md#뷰어에서-접근을-관리하기). |
| A pin is listed but its number is hidden | If marks are hidden, choose **Show again** in the status bar. Select the pin number in the list to [find the passage](handbook/viewer.md#조작-한눈에). |
| Limn can't find the file named by `--main` | Check that `--manuscript` points to the folder containing the file and give `--main` just its filename. For a nested `.tex` file, [use `--doc`](../README.md#review-other-documents). |
| The rebuild fails or the previous PDF stays on screen | Check the [error panel](handbook/build-sync.md#끝났을-때). On desktop, **Build error · View again** reopens it. Fix the error in the original project or install the missing tool, then choose **Rebuild PDF**. |
| A PDF pin has no source line | Pins on a [view-only PDF](handbook/domain.md#보기-전용-pdf) identify a page and region. For LaTeX, check that the build produces a `.synctex.gz` file and [rebuild the PDF](handbook/build-sync.md#재빌드-동기). |
| Port `18300` is in use | Omit `--port 18300` and open the address Limn prints. See [port selection](handbook/operations.md#포트-충돌-회피-강제). |

## More help

- **Share a review** · [Private network setup](../README.md#share-a-manuscript) · [Security and reporting](../SECURITY.md)
- **Review other files** · [PDFs, figures, Markdown, text and source code](../README.md#review-other-documents)
- **Work with an agent** · [Agent skill](../skill/SKILL.md) · [HTTP API and `pins.md`](handbook/api.md)
- **Contribute** · [Contribution guide](../CONTRIBUTING.md) · [Verification](handbook/verification.md) · [Release notes](../CHANGELOG.md)

The [System Handbook](handbook/index.md) documents current behavior in Korean, including the detailed topics linked above. For historical context, see the [decision records](adr/index.md), [specifications](superpowers/specs/) and [implementation plans](superpowers/plans/).
