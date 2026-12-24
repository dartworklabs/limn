/** The file names in the text of a Git patch, read back from how Git writes them. */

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

export { patchPath, unquotedPath };
