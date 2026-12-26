// ------------------------------------------------ The changes view's source comparison (docs/handbook/viewer.md §변경 보기)
// A patch drawn for a reader: the file's name, numbered lines with their sign, the words that changed marked, and a plain
// break between two places of a file.
import { html, type Html } from '../platform/markup.ts';
import { markHiddenHtml } from '../platform/hidden-chars.ts';
import { unquotedPath } from '../platform/git-patch.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { commonSubsequence } from './rules-sequence.ts';
import type { CompareBudget } from './rules-sequence.ts';

/** A stretch of a line's text, [from, to). */
type Stretch = [number, number];
/** A word (or a space, or a sign) of a passage: the patch line it stands in and where in that line's text. */
type DiffWord = { word: string; line: number; at: number };
const DIFF_WORD_STEPS = 400000; // comparison steps one patch may spend on its words (commonSubsequence)

/** The file a `diff --git` line names (git quotes a name that is not plain ASCII), or null when it names none. */
function patchFileName(head: string): string | null {
  const quoted = / "b\/((?:[^"\\]|\\.)*)"$/.exec(head);
  if (quoted) return unquotedPath(quoted[1]);
  const same = /^diff --git a\/(.+) b\/\1$/.exec(head); // a folder may itself end in ` b`: `part b/intro.tex`
  if (same) return same[1];
  const at = head.lastIndexOf(' b/');
  return at < 0 ? null : head.slice(at + 3);
}
/** Cut a patch into its files: each one's name (its number when the header does not say it) and its own text. */
function revisionFiles(patch: string) {
  const starts: { at: number; head: string }[] = [];
  const fileHeader = /^diff --git .+$/gm;
  let match;
  while ((match = fileHeader.exec(patch)) !== null) starts.push({ at: match.index, head: match[0] });
  return starts.map((start, index) => ({
    name: patchFileName(start.head) ?? translateTemplate('파일 {n}', { n: index + 1 }),
    text: patch.slice(start.at, index + 1 < starts.length ? starts[index + 1].at : undefined),
  }));
}
/** The words each side has exactly once, as pairs of their places: the most of them that stand in the same order on
 * both sides. Pure. */
function wordsSharedOnce(before: { word: string }[], after: { word: string }[]): [number, number][] {
  type Pair = { beforeAt: number; afterAt: number; previous: Pair | null };
  const placesOnce = (words: { word: string }[]) => {
    const places = new Map<string, number>();
    words.forEach(({ word }, index) => places.set(word, places.has(word) ? -1 : index));
    return places;
  };
  const beforeOnce = placesOnce(before),
    afterOnce = placesOnce(after),
    chains: Pair[] = []; // chains[n]: of the chains of n + 1 pairs, the end of the one that ends first in after
  for (const [word, beforeAt] of beforeOnce) {
    const afterAt = afterOnce.get(word) ?? -1;
    if (beforeAt < 0 || afterAt < 0) continue;
    let low = 0,
      high = chains.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (chains[middle].afterAt < afterAt) low = middle + 1;
      else high = middle;
    }
    chains[low] = { beforeAt, afterAt, previous: low ? chains[low - 1] : null };
  }
  const pairs: [number, number][] = [];
  for (let pair = chains.at(-1) ?? null; pair; pair = pair.previous) pairs.push([pair.beforeAt, pair.afterAt]);
  return pairs.reverse();
}
/** The words of a rewritten passage that the other side does not have (alone, each side's in its order), and whether the
 * sides share any word at all. Sides too long for what the budget has left are compared stretch by stretch, between the
 * words both have once (wordsSharedOnce); a stretch still too long is all alone. Pure but for the budget. */
function wordsAlone<Entry extends { word: string }>(
  before: Entry[],
  after: Entry[],
  budget: { left: number },
): { alone: Entry[]; shared: boolean } {
  const alone: Entry[] = [],
    same = (one: Entry, other: Entry) => one.word === other.word;
  let shared = false;
  const compare = (left: Entry[], right: Entry[]) => {
    let start = 0,
      leftEnd = left.length,
      rightEnd = right.length;
    while (start < leftEnd && start < rightEnd && same(left[start], right[start])) start++;
    while (leftEnd > start && rightEnd > start && same(left[leftEnd - 1], right[rightEnd - 1])) {
      leftEnd--;
      rightEnd--;
    }
    // what commonSubsequence spends: a walk along both sides and a cell for each pair of words between their common ends
    if ((leftEnd - start) * (rightEnd - start) + left.length + right.length <= budget.left) {
      for (const step of commonSubsequence(left, right, same, budget)) {
        if (step.a < 0) alone.push(right[step.b]);
        else if (step.b < 0) alone.push(left[step.a]);
        else if (left[step.a].word.trim()) shared = true;
      }
      return;
    }
    shared ||= left.some(({ word }, index) => (index < start || index >= leftEnd) && !!word.trim());
    const leftRest = left.slice(start, leftEnd),
      rightRest = right.slice(start, rightEnd),
      pairs = wordsSharedOnce(leftRest, rightRest);
    if (!pairs.length) {
      for (const entry of [...leftRest, ...rightRest]) alone.push(entry);
      return;
    }
    shared = true;
    let leftAt = 0,
      rightAt = 0;
    for (const [nextLeft, nextRight] of [...pairs, [leftRest.length, rightRest.length]]) {
      compare(leftRest.slice(leftAt, nextLeft), rightRest.slice(rightAt, nextRight));
      leftAt = nextLeft + 1;
      rightAt = nextRight + 1;
    }
  };
  compare(before, after);
  return { alone, shared };
}
/** What a rewritten passage changed: each run of removed lines is compared, word by word, with the added lines right
 * under it. Returns, per line of the patch, the stretches of its text (after the sign) that the other side does not
 * have. A run with no counterpart, or with no word in common, has none: all of it is the change. The comparison steps
 * are spent from budget. Pure but for the budget. */
function changedWords(lines: string[], budget: CompareBudget = { left: DIFF_WORD_STEPS }): Map<number, Stretch[]> {
  const marks = new Map<number, Stretch[]>();
  const words = (from: number, to: number) => {
    const out: DiffWord[] = [];
    for (let index = from; index < to; index++) {
      const text = lines[index].slice(1).replace(/\r$/, '');
      for (const match of text.matchAll(/[\p{L}\p{N}\p{M}]+|[ \t]+|./gsu))
        out.push({ word: match[0], line: index, at: match.index });
      if (index < to - 1) out.push({ word: ' ', line: index, at: text.length }); // a line end reads as a space
    }
    return out;
  };
  const mark = (entry: DiffWord) => {
    const runs = marks.get(entry.line) || [],
      last = runs[runs.length - 1],
      end = entry.at + entry.word.length;
    if (last && last[1] === entry.at) last[1] = end;
    else runs.push([entry.at, end]);
    marks.set(entry.line, runs);
  };
  let start = 0,
    inHunk = false;
  while (start < lines.length) {
    if (lines[start].startsWith('diff --git ')) inHunk = false;
    else if (lines[start].startsWith('@@ ')) inHunk = true;
    // Above a hunk, `--- ` names the file's old side; in one, it is a removed line that begins with two dashes.
    if (!inHunk || !lines[start].startsWith('-')) {
      start++;
      continue;
    }
    let gone = start;
    while (gone < lines.length && lines[gone].startsWith('-')) gone++;
    // `\ No newline at end of file` under a file's last line stands between the two sides, not in either.
    const from = lines[gone]?.startsWith('\\') ? gone + 1 : gone;
    let added = from;
    while (added < lines.length && lines[added].startsWith('+')) added++;
    if (added > from) {
      const { alone, shared } = wordsAlone(words(start, gone), words(from, added), budget);
      if (shared) alone.forEach(mark);
    }
    start = added;
  }
  return marks;
}
/** A diff line's text with its changed stretches marked, two with only space between them as one. Pure. */
function markedDiffLine(text: string, runs: Stretch[] | undefined): Html {
  const parts: Html[] = [],
    joined: Stretch[] = [];
  for (const [from, to] of runs || []) {
    const last = joined[joined.length - 1];
    if (last && !text.slice(last[1], from).trim()) last[1] = to;
    else joined.push([from, to]);
  }
  let at = 0;
  for (const [from, to] of joined) {
    parts.push(html`${markHiddenHtml(text.slice(at, from))}`);
    if (text.slice(from, to)) parts.push(html`<mark>${markHiddenHtml(text.slice(from, to))}</mark>`);
    at = to;
  }
  return html`${parts}${markHiddenHtml(text.slice(at))}`;
}
/** One drawn line of a patch: its number, its sign (none for a line that is not the file's text) and its text. */
function diffLine(kind: string, number: number | string, sign: string, text: Html | string): Html {
  return html`<span class="rd-line rd-${kind}"><span class="rd-no" aria-hidden="true">${number}</span>${sign ? html`<span class="rd-sign">${sign}</span>` : ''}<span class="rd-code" translate="no">${text}</span></span>`;
}
/** A patch as numbered lines (file, hunk, add, del, context, meta). The code itself is the manuscript's text, so it is
 * translate="no"; each character that would hide or reorder a line is in its box (markHiddenHtml) - a change a person
 * reviews never reads as another text. The CR a CRLF file's line ends in is that line end, not text: it is left out.
 * Git's bookkeeping that repeats what is drawn (index, similarity, ---/+++, @@) is left out too: the file's name, the
 * line numbers and the break between two places say it. What only git says (a rename, a mode, a new file) stays. */
function renderRevisionDiff(patch: string): Html {
  const lines = String(patch || '').split('\n');
  if (lines[lines.length - 1] === '') lines.pop();
  const changed = changedWords(lines);
  let oldLine: number | null = null,
    newLine: number | null = null,
    inHunk = false;
  return html`${lines.map((line, index) => {
    const text = line.endsWith('\r') ? line.slice(0, -1) : line;
    if (line.startsWith('diff --git ')) {
      inHunk = false;
      oldLine = newLine = null;
      return diffLine('file', '', '', markHiddenHtml(patchFileName(text) ?? text));
    }
    if (line.startsWith('@@ ')) {
      inHunk = true;
      const at = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(line);
      oldLine = at ? Number(at[1]) : null;
      newLine = at ? Number(at[2]) : null;
      return html`<span class="rd-line rd-hunk" aria-hidden="true"></span>`;
    }
    if (!inHunk && /^(index |similarity index |--- |\+\+\+ )/.test(line)) return '';
    const code = () => markedDiffLine(text.slice(1), changed.get(index));
    if (line.startsWith('+')) return diffLine('add', newLine === null ? '' : newLine++, '+', code());
    if (line.startsWith('-')) return diffLine('del', oldLine === null ? '' : oldLine++, '−', code());
    if (line.startsWith(' ')) {
      const number = newLine === null ? '' : newLine++;
      if (oldLine !== null) oldLine++;
      return diffLine('context', number, ' ', code());
    }
    const quoted = /^((?:rename|copy) (?:from|to) )"(.*)"$/.exec(text);
    return diffLine('meta', '', '', markHiddenHtml(quoted ? quoted[1] + unquotedPath(quoted[2]) : text));
  })}`;
}
export { changedWords, markedDiffLine, renderRevisionDiff, revisionFiles, wordsAlone };
