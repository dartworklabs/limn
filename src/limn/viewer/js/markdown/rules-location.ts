/** Locate a saved selection for reading without changing the source coordinates used by editing. */
interface ReadingLines {
  lo: number;
  hi: number;
  context: boolean;
}

/** Match the spelling used by stored source anchors. Keep punctuation and case. */
function normalizedLine(text: string) {
  return text.replace(/\s+/gu, ' ').trim();
}

/** A plain quotation can cross a soft line break and inline formatting markers. Never cross a blank line. */
function words(text: string) {
  return normalizedLine(text.replace(/[*`~]/gu, ''));
}

/** Share normalized source and quote text within a single redraw. No state survives a source refresh. */
function sourceIndex(source: string[]) {
  let normalized: string[] | undefined, plain: string[] | undefined, body: string | undefined;
  return {
    lines: () => (normalized ??= source.map(normalizedLine)),
    passage: (quote: string) => {
      plain ??= source.map((line) => words(line) || '\0');
      body ??= plain.join(' ');
      return uniquePassage(plain, body, quote);
    },
  };
}

/** Return a range only when the complete passage occurs in one place in the document. */
function uniquePassage(lines: string[], body: string, quote: string): ReadingLines | null {
  const needle = words(quote);
  if (needle.length < 12 || new Set(needle.match(/[\p{L}\p{N}]/gu)).size < 6) return null;
  const at = body.indexOf(needle);
  if (at < 0 || body.indexOf(needle, at + 1) >= 0) return null;
  let start = 0,
    low = 0;
  for (const [index, line] of lines.entries()) {
    const end = start + line.length;
    if (!low && end > at) low = index + 1;
    if (end >= at + needle.length) return { lo: low, hi: index + 1, context: false };
    start = end + 1;
  }
  return null;
}

/** A destination identifies a standalone image across a caption edit. Do not guess by filename alone. */
function imageDestination(line: string) {
  return /^!\[[^\]]*\]\((\S+)\)$/u.exec(line)?.[1];
}

/** Recover the nearest enclosing pair only when the two anchor lines identify a single range.
 * The ends can move independently when the middle of a block was edited. */
function pairedRange(lines: string[], anchor: PinAnchor, length: number, inside: ReadingLines | null) {
  const { head, tail, head_off, tail_off } = anchor;
  const single = length === 1 + head_off + tail_off;
  let result: ReadingLines | null = null;
  let start = -1;
  for (const [i, line] of lines.entries()) {
    if (line === head && (single || head !== tail || start < 0)) start = i;
    if (line !== tail || start < 0 || (!single && start === i)) continue;
    const low = start + 1 - head_off,
      high = i + 1 + tail_off;
    start = -1;
    if (low < 1 || high > lines.length || (inside && (low > inside.lo || high < inside.hi))) continue;
    if (result) return null;
    result = { lo: low, hi: high, context: false };
  }
  return result;
}

/** Select a distinctive surviving context only for a jump, never as a permanent line highlight. */
function contextLine(lines: string[], head: string): ReadingLines | null {
  const image = imageDestination(head);
  const seeds = [head.slice(0, 20), head.slice(-20)].filter(
    (seed) => seed.length === 20 && new Set(seed.match(/[\p{L}\p{N}]/gu)).size >= 8,
  );
  if (!image && !seeds.length) return null;
  let result: ReadingLines | null = null;
  for (const [index, line] of lines.entries()) {
    if (image ? imageDestination(line) !== image : !seeds.some((seed) => line.includes(seed))) continue;
    if (result) return null;
    result = { lo: index + 1, hi: index + 1, context: !image };
  }
  return result;
}

/** Resolve a pin against one current source snapshot. Repeated fences and math delimiters do not
 * identify a block on their own. A quote from its body distinguishes it from a neighbouring block. */
function locateSourceLines(pin: Pin, source: string[], index = sourceIndex(source)): ReadingLines | null {
  const { lo: low, hi: high, anchor, quote } = pin;
  if (!low || !high || high < low || !source.length) return null;
  const stored = high <= source.length && !pin.stale ? { lo: low, hi: high, context: false } : null;
  if (!anchor?.head || !anchor.tail) return stored;
  const { head, tail, head_off, tail_off } = anchor;
  const wrapped = /^(?:`{3,}|~{3,}|\$\$|\\begin\{)/u.test(head) && low !== high;
  if (
    !wrapped &&
    stored &&
    normalizedLine(source[low - 1 + head_off] ?? '') === head &&
    normalizedLine(source[high - 1 - tail_off] ?? '') === tail
  )
    return stored;
  const lines = index.lines();
  const excerpt = quote && (wrapped || quote.length < 160) ? index.passage(quote) : null;
  const pair = pairedRange(lines, anchor, high - low + 1, excerpt);
  if (pair && (!wrapped || excerpt || !quote)) return pair;
  if (excerpt && (wrapped || (quote && words(head).includes(words(quote))) || low !== high)) return excerpt;
  return contextLine(lines, head);
}

/** The first two places (their first lines) where lines of text stand in source, whole and together. */
function placesOf(source: string[], text: string[]): number[] {
  const places: number[] = [];
  for (let start = 1; start + text.length - 1 <= source.length && places.length < 2; start++)
    if (text.every((line, index) => source[start - 1 + index] === line)) places.push(start);
  return places;
}

/** Where lines known by their text stand in the source now, or null when they no longer do. The same lines at the same
 * numbers are that place. Else the one place in the source where those very lines stand together - text was added or
 * removed above them, the common change - is. Lines that changed, or that stand in two places, have no place this can
 * vouch for. */
function linesWhere(source: string[], want: { lo: number; text: string }): { lo: number; hi: number } | null {
  const text = String(want.text).split('\n'),
    lineCount = text.length;
  if (
    want.lo >= 1 &&
    want.lo - 1 + lineCount <= source.length &&
    text.every((line, index) => source[want.lo - 1 + index] === line)
  )
    return { lo: want.lo, hi: want.lo + lineCount - 1 };
  const [only, another] = placesOf(source, text);
  return only !== undefined && another === undefined ? { lo: only, hi: only + lineCount - 1 } : null;
}

/** The lines a numbered snippet ('   40  text' lines, limn.pins.location.mapping.snippet) holds, by number. */
function snippetLines(snippet: string | undefined): Map<number, string> {
  const lines = new Map<number, string>();
  for (const row of String(snippet || '').split('\n')) {
    const match = /^\s*(\d+)(?: {2}(.*))?$/.exec(row);
    if (match) lines.set(Number(match[1]), match[2] || '');
  }
  return lines;
}

/** Where lines first..last of one version of a source (before) stand in a later one (after), or null when that cannot be
 * told. Lines above every change keep their numbers and lines below every change keep their distance to the end, also
 * where the same text stands more than once. Between the changes only text that stands once in both versions is known
 * again: a line like 'enabled = true' that several sections write names none of them. */
function carriedLines(before: string[], after: string[], first: number, last: number) {
  if (first < 1 || last > before.length) return null;
  const shift = after.length - before.length,
    shared = Math.min(before.length, after.length);
  let top = 0,
    bottom = 0;
  while (top < shared && before[top] === after[top]) top++;
  while (bottom < shared && before[before.length - 1 - bottom] === after[after.length - 1 - bottom]) bottom++;
  const above = last <= top,
    below = first > before.length - bottom;
  if (above && (!below || shift === 0)) return { lo: first, hi: last };
  if (below && !above) return { lo: first + shift, hi: last + shift };
  const text = before.slice(first - 1, last),
    [place, another] = placesOf(after, text);
  if (place === undefined || another !== undefined || placesOf(before, text).length > 1) return null;
  return { lo: place, hi: place + last - first };
}

export { locateSourceLines, sourceIndex, linesWhere, snippetLines, carriedLines };
export type { ReadingLines };
