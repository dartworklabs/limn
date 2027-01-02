# Limn user guide

English · [한국어](README.ko.md)

Select what needs fixing as you read and leave a note. Limn finds the source file and lines behind the passage and keeps them with your note as a **pin**, so a co-author or an AI agent edits exactly those lines.

- **[I got a review link](#your-first-pin)**

  Leave your first pin in the browser. There is no Limn to install.
- **[I want my manuscript reviewed](../README.md#install)**

  Install Limn and open the manuscript, then share it with your co-authors.
- **[I want an AI agent to make the edits](../README.md#work-with-an-agent)**

  The agent reads the pins and edits the source. You check the result.

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="site/static/film/film-desk.en.dark.jpg">
  <source media="(prefers-reduced-motion: reduce)" srcset="site/static/film/film-desk.en.light.jpg">
  <source media="(prefers-color-scheme: dark)" srcset="assets/walkthrough/scene.dark.en.gif">
  <img src="assets/walkthrough/scene.en.gif" width="880" alt="A sentence is selected in the PDF and a note is typed. A pin with its source lines appears, an agent edits those lines, and a person confirms the result.">
</picture>

1. Select the sentence to fix.
2. Write a note and save it.
3. A pin appears with its source lines.
4. An agent edits those lines.
5. Read the result and confirm.

## Your first pin

Open the address you were sent and the manuscript appears. Four steps leave your first pin. The pictures show a phone, and a computer takes the same steps. If the address doesn't open, start with [Open the review link](#open-the-review-link).

1. **Select the sentence.** In a PDF, drag over it with a mouse, or long-press its paragraph on a phone. In Markdown, click or tap the paragraph. The sentence in the picture is missing a unit after 15.

   <img src="assets/walkthrough/step-1.en.png" width="376" alt="The sentence to pick is just below the Results heading.">

2. **Write a note and save it.** Say what to change and choose **Save pin**. To ask something instead, turn on **Question** before saving.

   <img src="assets/walkthrough/step-2.en.png" width="376" alt="The note is filled in for line 3, with Save pin at the bottom right of the note box.">

3. **Open the saved pin.** Tap the number beside the sentence to read the note you just left.

   <img src="assets/walkthrough/step-3.en.png" width="376" alt="A green mark numbered 1 sits to the left of the highlighted sentence.">

4. **Talk in replies.** Tap **No. 1** above the note to open the pin's card. Choose **Reply**, type a message and choose **Send**.

   <img src="assets/walkthrough/step-4.en.png" width="376" alt="Pin No. 1 with the Reply box open and the Send button below it.">

Saving shows **Undo** beside the new mark for a few seconds, in case you pinned the wrong spot.

### Open the review link

Open the address the document's owner sent you. An address ending in `.ts.net` works only on the owner's private Tailscale network: install [Tailscale](https://tailscale.com/download) on the computer or phone you'll use, sign in with the account the owner invited, and open the link again.

Most reviewers can leave pins and replies. If the panel says **View-only access**, you can read the document and its pins but not add your own. Ask the owner for edit access.

### Open a server of several papers

If the address opens a list, choose your paper in it. A number beside a paper says how many of your pins an agent has answered and you have not checked yet; **For me to check** shows only those papers. **← Papers** at the top of a paper leads back to the list. Editors add a paper with **Add paper**.

### PDF

**With a mouse**, drag over the passage. Type a note in the box that appears and choose **Save pin**. For a question, turn on **Question** in the same box first.

<img src="assets/walkthrough/pdf.en.png" width="376" alt="The note box below the selected sentence shows main.tex L19-L20, Details, Question and Save pin.">

**On a touchscreen**, long-press a paragraph or turn on **Select** (the dashed square) and drag with one finger. Write your note and tap **Save pin**.

**Details** shows the source lines the pin will point to. To widen the range, choose a dimmed line above or below it, or pick a paragraph or environment from the row above the lines. To narrow it, choose **−** on its first or last line.

To read an English passage in Korean, drag over its text and choose **Translate to Korean**. The button appears when your browser can use its built-in translator. The first translation may need a language model download. Choose **Close translation** to hide the result. Your browser translates the selected text on your device, and Limn keeps the result only while you work with that selection.

To translate offline, prepare the manuscript and viewer files while you have a connection: open **Settings** (the gear button), choose the **Document** tab and select **Keep offline**. Complete one English-to-Korean translation to prepare the browser’s language pack, and leave the PDF open. Once offline, drag across another English passage and choose **Translate to Korean** in the note panel. On a narrow screen, tap the pin button at the bottom to open the panel after dragging. A long press or an area-only selection does not offer translation.

Select the number on the passage to read the note. If the pin panel is folded, the note appears in a small box beside the number. Select the pin number in that box, such as **No. 1**, to open the card. On the card, choose **Reply** to continue the discussion.

### Markdown

Click or tap a paragraph. The whole paragraph is selected and the note box opens. To practise on your computer, open the [sample document](#try-limn-without-tex).

### Review figures and diagrams

Click a figure to pin its paragraph. Use the magnifier to inspect it. In **Changes**, open a commit marked **Figure update** to compare versions even if the filename stayed the same. In a narrow pane, switch between **Previous** and **After**. Limn reads images committed to Git and referenced by a relative path on one line, such as `![Caption](fig/chart.png)`.

Flowcharts and sequence diagrams in `mermaid` fences appear in the document. Click a diagram to pin the entire block or choose **Source** and drag across a phrase to pin it. Unsupported diagrams stay readable as code.

## Review and discuss

A pin records your request. You, a co-author or an agent then edits the source file, and the pin moves through these states.

| State | What it means | What you can do |
| --- | --- | --- |
| **Open** | Waiting for someone to act on it. Its mark and dot are green. | Edit the note or reply. If you made the edit yourself, choose **Done**. |
| **In progress** | An open pin that an agent is working on. The badge shows its estimate. | Wait for the agent. **Release** clears the badge if the agent stopped. |
| **Awaiting review** | An agent finished and is waiting for a person to check. Its mark and dot are blue. | [Check the change](#check-an-agents-change), then **Confirm** or **Reply**. |
| **Done** | Confirmed by a person or closed by one. | Find it under the **Done** tab of the pin panel. A plain reply to a finished edit request reopens it. The line under the reply box says what your reply will do. |

### Check an agent's change

When an agent closes an edit request, the pin moves to **Awaiting review**. The **Review** tab in the pin panel and the blue number on the pin button show how many there are. Select the tab to see just these pins. In a PDF document, the **Review** row above the page also lists their numbers in page order. Choose a number, or the arrow buttons at the end of the row, to open them one by one and reply or confirm with the pin panel closed. A number with a question mark is a pin Limn couldn't place in the current PDF. Open it to see why.

<img src="assets/walkthrough/review.en.png" width="322" alt="Pin No. 1 awaiting review: the agent's reply and commit, the sentence before and after, and the Changes, Reply and Confirm buttons.">

1. Read the agent's reply on the card. It says what changed and names the commit.
2. Look at the revised passage on the page. If a PDF still shows the old text, choose **Rebuild PDF**. Markdown and text documents update on their own.
3. To see what changed, choose **Changes** on the card. The card shows the removed and added words. Choose the button again to close them. For the source before and after, choose **Open detailed comparison** below them. It opens the commit the agent named when it closed the pin, with the pin's lines highlighted. The line above the diff says which commit you're looking at. A pin that marks an area of the page rather than source lines opens this comparison straight away. If Limn can't find the named commit, it shows a recent commit that changed lines near the pin, or the latest commit, so check that it is the right change. Press Esc or choose **Manuscript** in the toolbar to go back.
4. If the change is right, choose **Confirm**. The pin moves to **Done**.
5. If something is still wrong, choose **Reply**, describe what remains and choose **Send**. A plain reply reopens the pin for the agent. If you @mention a person, the pin stays closed and the reply becomes a conversation with them. The line under the reply box tells you which will happen.

Anyone with edit access can confirm. The person who asked usually does.

### Talk in a pin

- **Reply** adds a message to the pin's thread. ⌘ Enter or Ctrl+Enter sends it. If the connection drops before a reply is sent, the browser you wrote it in keeps it. Choose **Open reply** in the status line and send it again.
- Type **@** in a note or reply to mention someone. **Pins that mention me** at the top of the list shows the open pins assigned to you and the questions that tag you.
- **Assignee** hands a pin to a person. Agents skip pins assigned to people.
- **Question** pins ask rather than request an edit. An agent answers in the thread without changing the manuscript.
- **Browser notifications** (in **Settings**, the gear button) tell you when someone assigns you a pin, mentions you, replies to your pin, reopens or deletes it, or when your pin is awaiting review. They work while a Limn tab is open on the tailnet address. When that tab is in front, the status line shows the news instead.

### Suggest the exact wording

For a small change you can write yourself, turn on **Suggested edit** before saving. Limn fills the box with the source lines in the pin's range. Change them to the text you want. The card shows your suggestion as a line-by-line change, and an agent puts it into those lines. It fixes only obvious typos on the way and asks first about anything that would change the meaning. Suggested edits work on line pins in LaTeX, Markdown and text documents.

### Give a verdict

Some documents offer verdict buttons such as **Accept**, **Hold** or **Remove** under the note field. After selecting with a mouse, open **Details** to see them. The document's repository defines the words and what each one means. Selecting a word saves your selection and note as a verdict pin right away.

- Some figure documents and view-only PDFs also put a row of verdict buttons under the page. It gives a verdict on the whole page. The keys **1**, **2**, **3**… press the buttons in order.
- Some buttons need a second press to confirm.
- To change a page verdict while it is still open, select the same word in the row again to withdraw it, then choose another. To remove any other verdict pin, choose **Erase** on its card. A saved verdict can't be edited.
- Only people give verdicts. Agents carry them out.

### Keep two language versions in step

When a paper is written in one language and translated into another, the host can open both as one translation pair: `limn doc pair <name> <source key> <translation key> --restart` on an instance, or `--pair` with `limn serve` ([Write a manuscript in two languages](../README.md#write-a-manuscript-in-two-languages)). Limn then matches the paragraphs of the two manuscripts.

The pair has a link, on at first. While it is on, an agent that works on a pin reads where the same passage stands in the other language version. It puts an edit that changes the meaning (content added or removed, a claim, number or term changed) into both manuscripts in one commit, and an edit that only polishes the wording into the pinned document alone. While you work on one language only, ask your agent to switch the link off. The agent then edits only the document you pinned.

While the link is on, Limn also notes the paragraphs whose source changed after the translation was last edited there, from the order of the commits in git. Ask your agent to bring those paragraphs up to date: it edits the translation and leaves the source as it is. The list holds candidates only, so a paragraph that is not on it may still say something different.

### Edit, move or delete a pin

- **Edit** changes the note or the line range.
- To move an open pin, choose **Edit**, then **Relocate**, select the new spot and choose **Change to this location**. On desktop you can also drag its number to the new spot, except in figure documents. Verdict pins, and pins that are done or awaiting review, keep their place.
- **Delete** moves the pin to **Trash**, where it stays for 30 days. To bring it back, open **Trash** under the **Pin** tab in **Settings** and choose **Restore**.
- **Done**, **Confirm**, **Delete** and **Send** each show **Undo** for a few seconds.

## The viewer at a glance

<img src="assets/walkthrough/viewer.en.png" width="760" alt="The viewer with six numbered regions: 1 the toolbar, 2 the outline, 3 the page, 4 the summary, 5 the pin list and 6 a pin card.">

1. **Toolbar.** At the top, switch between **Manuscript** and **Changes** (the history of edits), and open the pin panel or **Settings** (the gear button). Just above the page, search the text, rebuild the PDF and zoom. **Settings** holds the theme, language, notifications, **Trash**, **Download PDF** and **Help**.
2. **Outline.** Jump to a chapter or section.
3. **Page.** Drag to select a passage. Each pin's number sits at the corner of its passage, in the color of its state.
4. **Summary.** The source file, page count, commit and build time, and who you are signed in as.
5. **Pin list.** On desktop, click the right edge once to reopen the collapsed list. Tabs hold the open pins, the pins awaiting review and the **Done** pins. The menu below the tabs sorts open pins by **Newest**, **Position** or **Number**. **All documents** adds open pins from the other documents. The magnifier in the same row [finds a pin](#find-your-way).
6. **Pin card.** The number, source line and page, badges, the note and its thread, and actions. **View** scrolls the page to the passage.

### Find your way

- **Search the text** (⌘F or Ctrl+F) highlights each match on the page. Enter goes to the next match.
- Select the **page count** above the document to see which sections start on each page. Choose a page or type its number at the top of the list and press Enter.
- Hover over a linked citation, or over words such as "Figure 3" or "Eq. (2)" even without a link, to preview it without leaving your place. On a touchscreen, tap it.
- **Find pins** (the magnifier above the pin list, or `/`) looks for words in notes, replies, quoted text and author names, or for a pin number such as `#12`. Each tab shows how many pins it found. Turn on **All documents** to look in every document. Enter goes to the first result and Esc brings back the whole list.
- Select a pin's number on the page to open its card. Select the number on a card to go to the passage.
- **H** hides pin marks so you can read the page. Press it again or choose **Show again**.
- **Read results** in the **Done** section lists every finished request with the agent's explanation and the changed lines.
- A review with several documents shows a link for each above the page. **Ctrl+PgUp** and **Ctrl+PgDn** switch between them.

### Compare documents side by side

When the review has multiple documents, open **Side by side** from the top bar or the **View** menu. The open documents are labeled **Left** and **Right**, or **Top** and **Bottom** when stacked. **Both** means the same document is open in both panes. Drag a tab onto the pane you want to change and release when it highlights.

To search a side-pane PDF, choose the magnifier in that pane or press **⌘F** or **Ctrl+F** while the pane has focus. In the search field, **Enter** goes to the next match, **Shift+Enter** goes to the previous one and **Esc** closes the search. You can search both panes at the same time, with a separate query and current match in each. Search reads the text embedded in the PDF.

Hold **Shift** while clicking a tab, or focus it and press **Shift+Enter**, to open that document in the side pane. Both shortcuts also work on rows in the overflow list. Press **Shift+Enter** in its filter to open the first match in the side pane. On a touchscreen, start an overflow row's drag sideways so you can still scroll the list vertically. On a phone without document tabs, use the selector at the top of the side pane.

Press **Esc** or release outside the panes to cancel a drag. Closing the split or opening **Changes** also cancels it. The side pane is read-only. Use the swap button between the panes to bring its document into the main pane for pinning.

### What the badges mean

| Badge | Meaning |
| --- | --- |
| **Question** | The pin asks something. It is answered in the thread. |
| **Suggested edit** | The pin carries replacement text, shown as a change. |
| **In progress** | An agent is working on it, with an estimate. |
| **Needs Alice's review** | An agent closed the pin. Alice, who asked, should check it. |
| **Reopened** | Someone sent the pin back after it was closed. |
| **Moved +3 lines** | The manuscript changed above the passage, and Limn moved the pin to follow it. |
| **Location lost** | The passage's first sentence changed or was deleted, so Limn can't find it. If the pin is open, choose **Edit**, then **Relocate**, select the passage and choose **Change to this location**. |
| **Location uncertain** | Limn isn't sure the lines it found match what you selected. Check the source lines before relying on them. |
| **Past location** | Limn can't tell where the pin's lines are in the current PDF, so it draws no mark. Check the line range and note. |
| **Within #2's range**, **Encloses #2**, **Same range as #2**, **Partially overlaps #2** | Another open pin covers the same lines. Pins in the same range are best fixed together. |

### On a phone or tablet

- The pin list is a sheet at the bottom of the screen. The pin button at the bottom right opens it. Its orange number counts open pins, and its blue number counts pins awaiting review.
- Long-press a paragraph to select it, or turn on **Select** (the dashed square) and drag. Pinch to zoom the page.
- The page number in the bottom bar (such as **1/1**) opens a sheet for searching the text, switching documents, choosing a page and the outline.
- **Settings** holds the same items as on desktop. Drag the top edge of the sheet to change its height.
- Long-press a button to see what it does.

### Keyboard shortcuts

| Key | What it does |
| --- | --- |
| <kbd>⌘</kbd> <kbd>Enter</kbd> or <kbd>Ctrl</kbd> <kbd>Enter</kbd> | Save the pin, the edit or the reply |
| <kbd>Esc</kbd> | Close the newest thing: help, a menu, editing, the selection, then the pin find |
| <kbd>⌘</kbd> <kbd>F</kbd> or <kbd>Ctrl</kbd> <kbd>F</kbd> | Search the text. Enter and Shift+Enter move between matches |
| <kbd>/</kbd> | Find pins in the pin list |
| <kbd>⌘</kbd> or <kbd>Ctrl</kbd> with the wheel, <kbd>=</kbd>, <kbd>−</kbd> or <kbd>0</kbd> | Zoom the page. <kbd>0</kbd> fits it to the width |
| <kbd>H</kbd> | Hide or show pin marks. Hold to hide them only while pressed |
| <kbd>1</kbd> <kbd>2</kbd> <kbd>3</kbd>… | Give that verdict on the current page of a figure document or view-only PDF |
| <kbd>Ctrl</kbd> <kbd>PgUp</kbd>, <kbd>Ctrl</kbd> <kbd>PgDn</kbd>, <kbd>Alt</kbd> <kbd>1</kbd>…<kbd>9</kbd> | Switch documents |
| <kbd>⌘</kbd> <kbd>\\</kbd> or <kbd>Ctrl</kbd> <kbd>\\</kbd> | Open or close the pin panel |
| <kbd>?</kbd> | Open the viewer's help |

Single-letter keys work when the cursor is not in a text box.

## Try Limn without TeX

[Install Limn](../README.md#install), then open its sample from a terminal. The sample needs neither TeX nor Poppler.

```bash
limn demo
```

Leave the terminal open. In a browser on the same computer, open the address in the last line. A short document appears with three pins. Try these three things:

<img src="assets/walkthrough/demo.en.png" width="376" alt="Pin 2 of the sample is open below its sentence. It shows the agent's reply, “Changed 26 to 24.”, and the Changes, Reply and Confirm buttons, with Confirm framed.">

1. Select the blue **2**. An agent has already corrected this sentence. Read its reply and choose **Confirm**. The pin moves to **Done**, where the third pin already is.
2. Select the green **1**. Nobody has acted on this request yet.
3. Click the sentence under “Next time”, write a note and choose **Save pin**. That is your own first pin.

Press **Ctrl+C** in the terminal to stop. The sample and its pins are deleted. A sample that you start with `limn demo --keep ~/limn-demo` stays in that new folder, and when you stop it, Limn prints the command that opens it again.

To open your own Markdown or text file without TeX, see [review other documents](../README.md#review-other-documents).

## Troubleshooting

### Opening and access

| What you see | What to do |
| --- | --- |
| A `.ts.net` link doesn't open or times out | Check that Tailscale is running and signed in to the account the owner invited. Ask the owner whether the server is running. |
| The page says you have no access, or shows `403` | The owner may have limited the review to named people. Send the owner the Tailscale login you use. |
| You can read but can't save a pin | If the panel says **View-only access**, ask the owner for edit access. |
| A pin is listed but its number is hidden on the page | If marks are hidden, choose **Show again** in the status bar or press **H**. Select the pin number in the list to go to the passage. |
| A pin shows **Location lost** | The text it pointed to changed. If the pin is open, choose **Edit**, then **Relocate**, select the passage again and choose **Change to this location**. |

### Running a server

| What you see | What to do |
| --- | --- |
| You don't know what is wrong or how to open a manuscript | Run `limn doctor` in its folder. It says what is missing, whether the manuscript is open already, and which command to run next. |
| `limn: command not found` after installing | Run `uv tool update-shell`, then open a new terminal. |
| Limn says this account may not use Docker | Docker runs, but only for administrators. [Give your account access](https://docs.docker.com/engine/install/linux-postinstall/), sign out and in, then start Limn again. |
| Limn can't find the file named by `--main` | Check that `--manuscript` points to the folder containing the file and give `--main` just its filename. For a nested `.tex` file, [use `--doc`](../README.md#review-other-documents). |
| The rebuild fails or the previous PDF stays on screen | Read the error panel. On desktop, **Build error · View again** reopens it. Fix the error in the manuscript or install the missing tool, then choose **Rebuild PDF**. |
| The error panel says the Docker image has no package or font | See [a LaTeX package or font is missing](#a-latex-package-or-font-is-missing). |
| A PDF pin has no source line | Pins on a view-only PDF point to a page and region. For LaTeX, check that the build produces a `.synctex.gz` file, then rebuild the PDF. |
| Port `18300` is in use | Omit `--port 18300` and open the address Limn prints. |
| `tailscale: command not found` on macOS | See [where the Tailscale CLI is on your Mac](https://tailscale.com/kb/1080/cli). |
| An agent gets `401` | The agent sent no API token or an invalid one. See [work with an agent](../README.md#work-with-an-agent). |
| An agent gets `403` | Read the `reason` in the response. Usually the agent tried something its role doesn't allow, such as confirming a pin, giving a verdict or an owner-only action. Other reasons concern the address or headers the request used. |

### A LaTeX package or font is missing

When Limn runs LaTeX in Docker, a build sees the packages and fonts of the Docker image, not those on your computer. If one
is missing, the error panel ends with a line that starts with `Limn:` and names it. There are two ways out.

**Put the file in the manuscript folder.** This suits a journal's class or style file. For a font, copy the font file there and
use its file name, such as `\setmainfont{MyFont.ttf}`.

**Add the package to the image.** Find the Debian package that holds the file with the
[package search](https://packages.debian.org/#search_contents). `texlive-fonts-extra` holds `newtx`, `libertine`,
`fontawesome5`, `bbm` and `dsfont`, and takes 1.7 GB. Languages come one by one, such as `texlive-lang-german`. Then make an
image from Limn's and start Limn with it:

```bash
docker build --tag my-tex - <<EOF
FROM $(docker images --format '{{.Repository}}:{{.Tag}}' limn-tex | head -n 1)
RUN apt-get update && apt-get install -y --no-install-recommends texlive-lang-german
EOF
limn serve --main main.tex --tex-image my-tex
```

Give `--tex-image my-tex` at every start. After an update of Limn that makes a new image, make yours again.

## More help

- **Try it first** · [Try Limn without TeX](#try-limn-without-tex)
- **Something not working?** · [Troubleshooting](#troubleshooting)
- **Host a review** · [Install and update](../README.md#install) · [Share a manuscript](../README.md#share-a-manuscript) · [Keep a server running](../README.md#keep-a-server-running) · [Security](../SECURITY.md)
- **Review other files** · [PDFs, figures, Markdown, text and source code](../README.md#review-other-documents)
- **Work with an agent** · [Setup](../README.md#work-with-an-agent) · [Agent skill](../skills/limn/SKILL.md)
- **Contribute** · [Contribution guide](../CONTRIBUTING.md) · [Release notes](../CHANGELOG.md)

The viewer's own help (**?**) lists every control and term. Technical references for operators and contributors are in Korean: the [System Handbook](handbook/index.md) covers server options, the HTTP API and the `pins.md` format.
