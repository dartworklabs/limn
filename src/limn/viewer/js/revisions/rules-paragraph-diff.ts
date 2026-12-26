// The changes of a HWP or Word document, read from its patch (docs/handbook/viewer.md §변경 보기). The server writes it
// in git's own form with one paragraph a line, so line N is paragraph N. Pure.
import { patchPath } from '../platform/git-patch.ts';
import { PAIR_LIKENESS, wordLikeness, wordsOfText } from './rules-sequence.ts';

/** A paragraph of one side: its number there and its text ('' for one that holds no text). */
interface Paragraph {
  n: number;
  text: string;
}
/** One paragraph across the two sides: as it was and as it is now. Null: it is not on that side. Unchanged when both
 * sides have the same text. */
interface ParagraphStep {
  was: Paragraph | null;
  now: Paragraph | null;
}
/** Paragraphs of one side that are one paragraph of the other - one that was split, or several that were joined: the
 * steps `from` to `to` of a place, `to` included, and each side's paragraphs among them, in order. */
interface Regrouping {
  from: number;
  to: number;
  was: Paragraph[];
  now: Paragraph[];
}
/** What the patch of one document says: the places that changed, each with the unchanged paragraphs git put around it,
 * what git says of the file itself, and the sentences that came with the patch (that it was cut, that there is none). */
interface ParagraphPatch {
  places: ParagraphStep[][];
  made: boolean;
  removed: boolean;
  renamed: { from: string; to: string } | null;
  mode: { from: string; to: string } | null;
  notes: string[];
}
/** The most pairs one run of changed paragraphs weighs. Past it the paragraphs pair by their order alone. */
const MAX_WEIGHED_PAIRS = 40000;

function isEmptyParagraph(paragraph: Paragraph) {
  return !paragraph.text.trim();
}
/** Whether nothing happened to the paragraph of a step. */
function isUnchanged(step: ParagraphStep) {
  return !!step.was && !!step.now && step.was.text === step.now.text;
}

/** Which removed and added paragraphs of one run are one paragraph rewritten, as [removed, added] places in order: those
 * most alike by their words. Between two such pairs, as many removed as added pair by their order, and else as many
 * with text on both sides do. */
function pairParagraphs(removed: Paragraph[], added: Paragraph[]): [number, number][] {
  const out: [number, number][] = [],
    likely = likelyPairs(removed, added);
  let fromRemoved = 0,
    fromAdded = 0;
  for (const [endRemoved, endAdded] of [...likely, [removed.length, added.length]]) {
    let left = placesBetween(fromRemoved, endRemoved),
      right = placesBetween(fromAdded, endAdded);
    if (left.length !== right.length) {
      left = left.filter((at) => !isEmptyParagraph(removed[at]));
      right = right.filter((at) => !isEmptyParagraph(added[at]));
    }
    if (left.length === right.length) left.forEach((at, index) => out.push([at, right[index]]));
    if (endRemoved < removed.length && endAdded < added.length) out.push([endRemoved, endAdded]);
    fromRemoved = endRemoved + 1;
    fromAdded = endAdded + 1;
  }
  return out;
}
/** The whole numbers from `from` up to `to`, which is left out. */
function placesBetween(from: number, to: number) {
  return Array.from({ length: Math.max(0, to - from) }, (_, index) => from + index);
}
/** The pairs, in order on both sides, whose likeness adds up to the most, each at least PAIR_LIKENESS alike. */
function likelyPairs(removed: Paragraph[], added: Paragraph[]): [number, number][] {
  const width = added.length + 1;
  if (removed.length * added.length > MAX_WEIGHED_PAIRS) return [];
  const oldWords = removed.map((paragraph) => wordsOfText(paragraph.text)),
    newWords = added.map((paragraph) => wordsOfText(paragraph.text)),
    likeness = (left: number, right: number) =>
      oldWords[left].length && newWords[right].length ? wordLikeness(oldWords[left], newWords[right]) : 0;
  const best = new Float64Array((removed.length + 1) * width),
    alike = new Float64Array(best.length);
  for (let left = removed.length - 1; left >= 0; left--)
    for (let right = added.length - 1; right >= 0; right--) {
      const at = left * width + right,
        weight = likeness(left, right);
      alike[at] = weight >= PAIR_LIKENESS ? weight : 0;
      best[at] = Math.max(best[at + width], best[at + 1], alike[at] ? alike[at] + best[at + width + 1] : 0);
    }
  const out: [number, number][] = [];
  for (let left = 0, right = 0; left < removed.length && right < added.length;) {
    const at = left * width + right;
    if (alike[at] && best[at] === alike[at] + best[at + width + 1]) out.push([left++, right++]);
    else if (best[at] === best[at + width]) left++;
    else right++;
  }
  return out;
}
/** One run of removed and added paragraphs as steps, in reading order. */
function runSteps(removed: Paragraph[], added: Paragraph[]): ParagraphStep[] {
  const steps: ParagraphStep[] = [];
  let left = 0,
    right = 0;
  for (const [endRemoved, endAdded] of [...pairParagraphs(removed, added), [removed.length, added.length]]) {
    while (left < endRemoved) steps.push({ was: removed[left++], now: null });
    while (right < endAdded) steps.push({ was: null, now: added[right++] });
    if (left < removed.length && right < added.length) steps.push({ was: removed[left++], now: added[right++] });
  }
  return steps;
}
/** How often each word and mark stands in a text. */
function countedWords(text: string) {
  const counts = new Map<string, number>();
  for (const word of wordsOfText(text)) counts.set(word, (counts.get(word) || 0) + 1);
  return counts;
}
/** Take from `left` the words of `text` when more than half of them are there. Whether it did. */
function takeWords(left: Map<string, number>, text: string) {
  const words = countedWords(text);
  let all = 0,
    found = 0;
  for (const [word, count] of words) {
    all += count;
    found += Math.min(count, left.get(word) || 0);
  }
  if (found * 2 <= all) return false;
  for (const [word, count] of words) left.set(word, Math.max(0, (left.get(word) || 0) - count));
  return true;
}
/** The paragraphs of a place that were split or joined. A paragraph pairs with the one most like it (pairParagraphs), and
 * the rest of a split one stands beside that pair as an added paragraph. It is a part when more than half of its words are
 * ones the old text had and its rewriting has not; and the same with the sides changed for paragraphs that were joined.
 * Empty paragraphs between the parts are among them. */
function regroupedSteps(steps: ParagraphStep[]): Regrouping[] {
  const out: Regrouping[] = [];
  let floor = 0;
  steps.forEach((step, at) => {
    if (!step.was || !step.now || isUnchanged(step) || at < floor) return;
    for (const [whole, part, one, other] of [
      [step.was, step.now, 'now', 'was'],
      [step.now, step.was, 'was', 'now'],
    ] as const) {
      const left = countedWords(whole.text);
      for (const [word, count] of countedWords(part.text)) left.set(word, (left.get(word) || 0) - count);
      const reach = (direction: 1 | -1) => {
        let end = at;
        for (let next = at + direction; next >= floor && next < steps.length; next += direction) {
          const beside = steps[next][one];
          if (!beside || steps[next][other]) break;
          if (isEmptyParagraph(beside)) continue;
          if (!takeWords(left, beside.text)) break;
          end = next;
        }
        return end;
      };
      const from = reach(-1),
        to = reach(1);
      if (from === to) continue;
      const among = steps.slice(from, to + 1);
      out.push({
        from,
        to,
        was: among.flatMap((each) => each.was || []),
        now: among.flatMap((each) => each.now || []),
      });
      floor = to + 1;
      return;
    }
  });
  return out;
}
/** Read a document's patch. One the server cut ends inside a place: what is there of it is kept. A line outside the
 * places and git's own head is a sentence about the patch. */
function readParagraphPatch(patch: string): ParagraphPatch {
  const places: ParagraphStep[][] = [],
    head: string[] = [],
    notes: string[] = [];
  let steps: ParagraphStep[] | null = null,
    removed: Paragraph[] = [],
    added: Paragraph[] = [],
    was = 0,
    now = 0,
    inHead = patch.startsWith('diff --git ');
  const endRun = () => {
    steps?.push(...runSteps(removed, added));
    removed = [];
    added = [];
  };
  for (const line of patch.split('\n')) {
    const at = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    if (at || !line) {
      endRun();
      inHead = false;
      steps = null;
    }
    if (at) {
      [was, now] = [Number(at[1]), Number(at[2])];
      steps = [];
      places.push(steps);
    } else if (inHead) head.push(line);
    else if (!steps) {
      if (line) notes.push(line);
    } else if (line.startsWith('-')) removed.push({ n: was++, text: line.slice(1) });
    else if (line.startsWith('+')) added.push({ n: now++, text: line.slice(1) });
    else if (line.startsWith(' ')) {
      endRun();
      const text = line.slice(1);
      steps.push({ was: { n: was++, text }, now: { n: now++, text } });
    }
  }
  endRun();
  const about = head.join('\n'),
    after = (label: string) => head.find((line) => line.startsWith(label))?.slice(label.length) ?? null,
    pair = (from: string | null, to: string | null) => (from !== null && to !== null ? { from, to } : null);
  return {
    places,
    made: after('new file mode ') !== null,
    removed: after('deleted file mode ') !== null,
    renamed: pair(patchPath(about, 'rename from '), patchPath(about, 'rename to ')),
    mode: pair(after('old mode '), after('new mode ')),
    notes,
  };
}
export { isEmptyParagraph, isUnchanged, pairParagraphs, readParagraphPatch, regroupedSteps };
export type { Paragraph, ParagraphPatch, ParagraphStep, Regrouping };
