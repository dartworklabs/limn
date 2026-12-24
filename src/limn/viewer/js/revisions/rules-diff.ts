// A file's part of a source diff: its path and its patch text.
interface RevisionFile {
  name: string;
  text: string;
}

/** Read a path back from the inside of the quotes git writes it in: an escaped quote, backslash or control character,
 * and each byte of a character that is not ASCII. */
function unquotedPath(quoted: string): string {
  const encoder = new TextEncoder(),
    bytes: number[] = [];
  for (const [part, escaped] of quoted.matchAll(/\\([0-7]{3}|.)|[^\\]+/gs)) {
    if (escaped === undefined) bytes.push(...encoder.encode(part));
    else if (escaped.length === 3) bytes.push(parseInt(escaped, 8));
    else {
      const control = 'abtnvfr'.indexOf(escaped); // codes 7 to 13, in this order
      bytes.push(control < 0 ? escaped.charCodeAt(0) : control + 7);
    }
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
}
/** The path on the first line of a patch that starts with `label` ('--- ', 'rename to '), without the `side` before it
 * ('a/'); null without that line or that side ('/dev/null'). Git quotes a name that is not plain ASCII and puts a tab
 * after one with a space. */
function patchPath(patch: string, label: string, side = ''): string | null {
  const at = ('\n' + patch).indexOf('\n' + label);
  if (at < 0) return null;
  const line = patch.slice(at + label.length).split('\n', 1)[0],
    quoted = /^"(.*)"\t?$/.exec(line),
    path = quoted ? unquotedPath(quoted[1]) : line.split('\t', 1)[0];
  return path.startsWith(side) ? path.slice(side.length) : null;
}

/** Read the new-side line ranges of patch hunks, including the anchor of a deletion. */
function hunkRanges(text: string) {
  const out: number[][] = [];
  for (const match of String(text || '').matchAll(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/gm)) {
    const start = +match[1],
      count = match[2] === undefined ? 1 : +match[2];
    out.push([start, start + Math.max(count, 1) - 1]);
  }
  return out;
}

function pinFileIndex(files: RevisionFile[], file: string) {
  file = String(file || '');
  let best = -1,
    bestLength = 0;
  files.forEach((entry, index) => {
    const name = entry.name;
    if (name && (file === name || file.endsWith('/' + name)) && name.length > bestLength) {
      best = index;
      bestLength = name.length;
    }
  });
  return best;
}
// A target without lines (a region pin's) touches none.
function touchesPin(files: RevisionFile[], target: RevTarget, slack?: number) {
  const index = pinFileIndex(files, target.file),
    { lo: first, hi: last } = target;
  if (index < 0 || first == null || last == null) return false;
  const reach = slack == null ? 5 : slack;
  return hunkRanges(files[index].text).some(([start, end]) => end >= first - reach && start <= last + reach);
}

export { hunkRanges, patchPath, pinFileIndex, touchesPin, unquotedPath };
