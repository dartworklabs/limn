// A reading hint never owns the source coordinates. All offsets refer to the input
// text (PDF.js compact flow, or a source line), even when markup is discarded.
interface PassageHit {
  page: number;
  start: number;
  end: number;
}
interface Sentence extends PassageHit {
  text: string;
}

function letters(value: string) {
  return value
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]/gu, '');
}

function grams(text: string) {
  const result = new Set<string>();
  for (let i = 0; i + 3 <= text.length; i++) result.add(text.slice(i, i + 3));
  return result;
}

// Smith-Waterman with affine gaps: inserting an entire qualifier costs less
// than scattering the same number of unrelated characters. Linear space.
function alignment(query: string, target: string) {
  const row = new Int16Array(target.length + 1);
  const vertical = new Int16Array(row.length);
  let best = 0;
  for (let i = 0; i < query.length; i++) {
    let diagonal = 0,
      horizontal = 0;
    for (let j = 1; j <= target.length; j++) {
      vertical[j] = Math.max(row[j] - 15, vertical[j] - 1);
      horizontal = Math.max(row[j - 1] - 15, horizontal - 1);
      const score = Math.max(0, diagonal + (query[i] === target[j - 1] ? 12 : -6), vertical[j], horizontal);
      diagonal = row[j];
      row[j] = score;
      best = Math.max(best, score);
    }
  }
  return best / 12;
}

// For substantial rewrites insist on multiple disjoint runs in order, including
// one longer phrase. A single unchanged clause cannot identify the whole sentence.
function orderedRuns(query: string, target: string) {
  let cursor = 0,
    count = 0,
    covered = 0,
    longest = 0,
    first = -1,
    last = 0;
  for (let i = 0; i + 4 <= query.length; i++) {
    const seed = query.slice(i, i + 4);
    const start = target.indexOf(seed, cursor);
    if (start < 0 || target.indexOf(seed, start + 1) >= 0) continue;
    let size = 4;
    while (i + size < query.length && query[i + size] === target[start + size]) size++;
    if (first < 0) first = i;
    last = i + size;
    cursor = start + size;
    covered += size;
    count++;
    longest = Math.max(longest, size);
    i += size - 1;
  }
  return (
    count >= 3 && longest >= 8 && covered >= Math.max(20, query.length * 0.25) && last - first >= query.length * 0.5
  );
}

function sentences(text: string, page: number) {
  const rows: Sentence[] = [];
  for (const part of text.matchAll(/[^.!?。！？\u0005]+/gu)) {
    if (part[0].length > 320) continue;
    const value = letters(part[0]);
    if (value.length < 10) continue;
    rows.push({ page, start: part.index, end: part.index + part[0].length, text: value });
  }
  return rows;
}

// Only use the part of an anchor containing the selection. If a list title changed,
// its item body supplies context. Do not use arbitrary sentences from a long paragraph.
function probes(quote: string, head: string) {
  const selection = letters(quote);
  if (quote && !/\p{L}/u.test(selection)) return new Set<string>();
  const queries = new Set<string>();
  if (selection.length >= 12) queries.add(selection.slice(0, 240));
  const fragments = sentences(quote, 0);
  if (fragments.length > 1) {
    queries.add(fragments[0].text);
    queries.add(fragments[fragments.length - 1].text);
  }
  const source = head.replace(/\\(?:cite\w*|ref|label)\{[^{}]*\}/gu, '').replace(/\\[a-zA-Z]+/gu, '');
  const parts = sentences(source, 0);
  const related = parts.filter((part) => selection && part.text.includes(selection));
  if (related.length === 1) queries.add(related[0].text);
  else if (selection) {
    // A label may have changed before the body was rewritten. Require
    // corroboration from the item, not merely the presence of a list wrapper.
    const seeds = grams(selection);
    const overlaps = parts
      .map((part) => ({ part, shared: [...seeds].filter((key) => part.text.includes(key)).length }))
      .sort((left, right) => right.shared - left.shared);
    const first = overlaps[0];
    if (first && first.shared >= Math.max(3, seeds.size * 0.35) && first.shared >= (overlaps[1]?.shared || 0) + 2)
      queries.add(first.part.text);
    if (
      parts.length === 1 &&
      /^\s*\\item\b/u.test(head) &&
      parts[0].text.length >= 40 &&
      [...seeds].some((key) => parts[0].text.includes(key))
    )
      queries.add(parts[0].text);
  } else if (parts.length && letters(source).length >= 24 && !/^\s*\\item\s*\\textbf\{[^{}]*\}\s*$/u.test(head)) {
    queries.add(parts[0].text);
    queries.add(parts[parts.length - 1].text);
  }
  return queries;
}

/** Retrieve by rare character trigrams, then compare order and coverage of the
 * strongest candidates. A repeated or near-equal runner-up vetoes the suggestion. */
function passageIndex(pages: string[]) {
  const postings = new Map<string, Sentence[]>();
  // An incomplete index must never make a duplicate look unique.
  const oversized = pages.reduce((total, page) => total + page.length, 0) > 500_000;
  let nextPage = oversized ? pages.length : 0;
  function prepare(budget: number) {
    while (nextPage < pages.length && budget > 0) {
      const pageIndex = nextPage++;
      const page = pages[pageIndex];
      budget -= page.length + 1;
      for (const row of sentences(page, pageIndex + 1)) {
        for (const key of grams(row.text)) {
          const list = postings.get(key);
          if (!list) postings.set(key, [row]);
          else if (list.length <= 32) list.push(row);
        }
      }
    }
    return nextPage === pages.length;
  }
  function find(
    quote: string,
    head: string,
    reject?: (reason: 'limit' | 'ambiguous' | 'weak') => void,
  ): PassageHit | null {
    if (oversized) {
      reject?.('limit');
      return null;
    }
    if (quote.length > 2048 || head.length > 4096) return null;
    prepare(Infinity);
    const scores = new Map<Sentence, number>();
    const eligible = new Set<Sentence>();
    const quoteLength = letters(quote).length;
    for (const query of probes(quote, head)) {
      const keys = grams(query);
      if (keys.size < 10 || new Set(query.match(/\p{L}/gu)).size < 6) continue;
      // A shared model name, citation or URL in a different script is not
      // independent evidence about the prose around it.
      const localKeys = [...keys].filter((key) =>
        /^[\p{Script=Hangul}\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]+$/u.test(key),
      );
      const votes = new Map<Sentence, number>();
      for (const key of keys) {
        const list = postings.get(key);
        if (!list || list.length > 32) continue;
        const weight = 1 / Math.sqrt(list.length);
        for (const row of list) votes.set(row, (votes.get(row) || 0) + weight);
      }
      const candidates = [...votes].sort((left, right) => right[1] - left[1]);
      for (const [row, vote] of candidates.slice(0, 5)) {
        if (vote < 3 || vote < candidates[0][1] * 0.45) break;
        const corroborated =
          localKeys.length < 12 ||
          localKeys.filter((key) => row.text.includes(key)).length >= Math.max(3, localKeys.length * 0.12);
        const length = Math.min(query.length, row.text.length);
        const aligned = alignment(query, row.text);
        const coverage = aligned / length;
        if (vote < length * 0.08 || aligned < 9) continue;
        const strong = coverage >= 0.46 && vote >= 4 && row.text.length <= query.length * 2;
        const distributed = aligned >= 18 && coverage >= 0.32 && vote >= length * 0.16;
        const dispersed =
          head.length > 0 &&
          query.length > quoteLength &&
          !strong &&
          !distributed &&
          aligned >= 15 &&
          vote >= 12 &&
          vote >= length * 0.15 &&
          row.text.length <= query.length * 1.5 &&
          query.length <= row.text.length * 1.5 &&
          orderedRuns(query, row.text);
        // Even an ineligible near-match casts doubt on its neighbours.
        // A large raw selection needs support on each side of the rewrite.
        // With a contextual anchor we can also use a surviving clause.
        const supported =
          query.length < 40 ||
          query.length > quoteLength ||
          [query.slice(0, Math.floor(query.length / 2)), query.slice(Math.floor(query.length / 2))].every(
            (part) => [...grams(part)].filter((key) => row.text.includes(key)).length >= 3,
          );
        if (corroborated && supported && (strong || distributed || dispersed)) eligible.add(row);
        const score = aligned * coverage * Math.log2(1 + vote);
        scores.set(row, Math.max(scores.get(row) || 0, score));
      }
    }
    const [best, next] = [...scores].sort((left, right) => right[1] - left[1]);
    if (!best || !eligible.has(best[0])) {
      if (best) reject?.('weak');
      return null;
    }
    if (next && next[1] >= best[1] * 0.62) {
      reject?.('ambiguous');
      return null;
    }
    const { page, start, end } = best[0];
    return { page, start, end };
  }
  return { find, prepare };
}
export { passageIndex };
