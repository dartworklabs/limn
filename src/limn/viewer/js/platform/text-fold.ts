/** Text as the viewer's finds compare it, with the way back to the text it came from (the page search, the pin list's
 * find, a quote looked up again on a page). */
// The text as it is matched: Unicode NFKC (Hangul jamo composed, a letter and its combining mark joined, ligatures and
// full-width forms unfolded), lower case (Greek's final sigma as the other one and the German sharp s as ss, which
// their capitals read as), curly quotes and dashes as ' " and -, soft hyphens, zero-width marks and
// the sign of a letter that a PDF does not name dropped, the points of
// Hebrew and the vowel signs and long strokes of Arabic dropped, which a text may have and a keyboard leaves out, every run
// of white space one space; control characters dropped (the flow's break marks, searchFlow, never come from a page).
// Returns {t, at}: the folded text and, for each of its UTF-16 units, the index in the given text where the cluster it
// came from starts, then its length - so a match in t maps back to a run of the text. Pure.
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
          .replace(/\u03C2/g, '\u03C3')
          .replace(/\u00DF/g, 'ss')
          .replace(/[\u0000-\u0008\u000E-\u001F\u007F\u00AD\u200B-\u200D\u2060\uFEFF\uFFFD]/g, '')
          .replace(/[\u0591-\u05BD\u05BF\u05C1\u05C2\u05C4\u05C5\u05C7\u0640\u064B-\u065F\u0670]/g, '')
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
// The letters and marks at the places 16 to 31 of TeX's T1 fonts, but for a part of a sign and a mark without ink.
const PLACED: Readonly<Record<string, string>> = {
  '\u0010': '\u201C',
  '\u0011': '\u201D',
  '\u0012': '\u201E',
  '\u0013': '\u00AB',
  '\u0014': '\u00BB',
  '\u0015': '\u2013',
  '\u0016': '\u2014',
  '\u0019': '\u0131',
  '\u001A': '\u0237',
  '\u001B': 'ff',
  '\u001C': 'fi',
  '\u001D': 'fl',
  '\u001E': 'ffi',
  '\u001F': 'ffl',
};
/** The text a PDF page gives, with letters for the control characters in it. A TeX without the outlines of its T1 fonts
 * makes fonts of bitmaps, whose PDF names a letter by its place in the font alone: "first" reads as U+001C and "rst".
 * No text on a page has such a character by right. Pure. */
function placedLetters(text: string): string {
  return text.replace(/[\u0010-\u001F]/g, (place) => PLACED[place] ?? place);
}
export { placedLetters, searchFold };
