/** Text as the viewer's finds compare it, with the way back to the text it came from (the page search, the pin list's
 * find, a quote looked up again on a page). */
// The text as it is matched: Unicode NFKC (Hangul jamo composed, a letter and its combining mark joined, ligatures and
// full-width forms unfolded), lower case, curly quotes and dashes as ' " and -, soft hyphens and zero-width marks
// dropped, every run of white space one space; control characters dropped (the flow's break marks, searchFlow, never
// come from a page). Returns {t, at}: the folded text and, for each of its UTF-16 units, the index in the given text
// where the cluster it came from starts, then its length - so a match in t maps back to a run of the text. Pure.
function searchFold(text: string): { t: string; at: number[] } {
  const plain: Record<string, string> = {
      '\u2018': "'",
      '\u2019': "'",
      '\u201A': "'",
      '\u201C': '"',
      '\u201D': '"',
      '\u201E': '"',
    },
    folded: string[] = [],
    at: number[] = [];
  text = String(text);
  // A cluster: Hangul jamo that compose one syllable, or one character, each with the combining marks after it; or a
  // run of spaces.
  const cluster =
    /[\u1100-\u115F\uA960-\uA97C]+[\u1160-\u11A7\uD7B0-\uD7C6]*[\u11A8-\u11FF\uD7CB-\uD7FB]*\p{M}*|\s+|[^]\p{M}*/gu;
  for (const match of text.matchAll(cluster)) {
    const clusterText = /^\s+$/.test(match[0])
      ? ' '
      : match[0]
          .normalize('NFKC')
          .toLowerCase()
          .replace(/[\u0000-\u0008\u000E-\u001F\u007F\u00AD\u200B-\u200D\u2060\uFEFF]/g, '')
          .replace(/[\u2018\u2019\u201A\u201C\u201D\u201E]/g, (quote) => plain[quote])
          .replace(/[\u2010-\u2015\u2212]/g, '-')
          .replace(/\s+/g, ' ');
    for (let k = 0; k < clusterText.length; k++) {
      if (clusterText[k] === ' ' && folded[folded.length - 1] === ' ') continue;
      folded.push(clusterText[k]);
      at.push(match.index);
    }
  }
  at.push(text.length);
  return { t: folded.join(''), at };
}
export { searchFold };
