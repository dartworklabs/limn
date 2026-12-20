interface InlineEdit {
  before: string;
  after: string;
}

/** Read complete hunks only. Context lines separate each pair of changed passages, even within one hunk. */
function inlinePairs(diff: string, expected: number): InlineEdit[] | null {
  const edits: InlineEdit[] = [];
  let before: string[] = [],
    after: string[] = [];
  function flush() {
    if (!before.length && !after.length) return;
    edits.push({ before: before.join('\n'), after: after.join('\n') });
    before = [];
    after = [];
  }
  let oldLeft = 0,
    newLeft = 0;
  for (const line of diff.split(/\r?\n/)) {
    if (line === '\\ No newline at end of file') continue;
    if (!oldLeft && !newLeft) {
      flush();
      const header = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(line);
      if (header) {
        oldLeft = Number(header[1] ?? 1);
        newLeft = Number(header[2] ?? 1);
      }
      continue;
    }
    if (line.startsWith('-')) {
      before.push(line.slice(1));
      oldLeft--;
    } else if (line.startsWith('+')) {
      after.push(line.slice(1));
      newLeft--;
    } else if (line.startsWith(' ')) {
      flush();
      oldLeft--;
      newLeft--;
    } else return null;
    if (oldLeft < 0 || newLeft < 0) return null;
  }
  flush();
  if (oldLeft || newLeft || edits.length !== expected || edits.some((edit) => edit.before === edit.after)) return null;
  return edits;
}
export { inlinePairs };
export type { InlineEdit };
