# HWP and Word pins

The subsection's title ends with `— 번호는 문단 번호` ("the numbers are paragraph numbers"): a `.hwp`, `.hwpx` or `.docx` file. `보고서.hwp L41-L43` means paragraphs 41 to 43, counted from 1 in file order, those in table cells, text boxes and notes included. These files are packages of binary or XML parts. Never open one as text, unpack it or convert it to another format and back: that loses the layout. Use `limn para`, which changes one paragraph and leaves every other byte of the text alone. It works on the file itself, on any machine with Limn, and needs neither the server nor Docker.

```bash
limn para show 보고서.hwp 39-45                                   # number, tab, text; one paragraph a line
limn para set 보고서.hwp 41 --was '<the text now>' --text '<the new text>'
limn para insert 보고서.hwp --after 41 --text '<a new paragraph>'  # takes over the look of paragraph 41
limn para delete 보고서.hwp 42 --was '<the text now>'
```

## Procedure

Follow §Processing pins of SKILL.md with these differences.

1. **Read around the pin** with `show`, a few paragraphs on each side. An empty line can hold a table or a picture.
2. **Edit one paragraph at a time.** `--was` is the whole text as `show` prints it, spaces at the ends included. Quote both texts for the shell; a text that begins with a hyphen is written `--text='-3%'`. A new text is one paragraph without line breaks or tabs: insert one paragraph for each further line.
3. **Go from the last paragraph to the first** when you insert or delete, because every number behind the change moves by one. Look again with `show` before the next edit.
4. **A suggested edit** (`제안 수정`) has one paragraph on each line. Set the paragraphs that differ, then insert or delete the rest.
5. **Check the served PDF** as for a manuscript: `POST <base>/api/rebuild?async=1&doc=<key>`. The rendering can break lines differently from Hancom Office or Word, so judge the words, not the line breaks.
6. **Commit, then close** with the commit as `ref` and with `changes` as paragraph ranges in the numbering after your edit. The reviewer then sees each of those paragraphs before and after, with the changed words marked, on the card and under **Changes** (변경사항). Without a commit there is nothing to show, so put the old and the new wording in `reply`. `git diff` calls these files binary: check your edit with `limn para show`. A commit that changed only formatting shows no words, so say in `reply` what changed.

## When it refuses

Exit status 1 means that nothing was changed; the message says why.

| Message | What to do |
| --- | --- |
| `the paragraph reads otherwise now` | Somebody edited it, or the number moved. Look again with `show` and find the paragraph the pin means |
| `a word processor has the file open` | Ask the user to close it there. Do not delete the lock file |
| `the file changed meanwhile` | Start over from `show` |
| `the file is read-only` | Ask the user. Do not change the file's permissions |
| It holds a table, a picture, a note, a field, a tracked change; `it lies in a field or a tracked change`; a text box in Word. A Word control that shows a value kept elsewhere, such as the document's title, counts as a field | Do not work around it. Reply with the wording you propose and leave the pin open for a person |

Hancom Office leaves no sign that it has a file open. When the user may have the document open in it, ask them to close it first, or their next save overwrites your edit.

Table rows and columns, pictures, fonts and other formatting are outside this command: reply with what is needed and leave the pin open. Every edit prints where the file as it was is kept (`the file as it was: …`); copy that back to undo it, after checking that nobody edited the document since.
