// Comparing two sequences and two texts: what the changes view's comparisons share. Pure.

// the most cells one block or word comparison fills; past it the blocks between the common ends are all changed
const MAX_DIFF_CELLS = 4e6;
// One step of a comparison of two sides (commonSubsequence, blockOps): the item kept (eq), taken out (del, a only),
// added (ins, b only), changed in place (mod), or moved (from where it was, to where it is now); a and b index the old
// and the new side's items (-1 for none), and how says what split or joined between two kept blocks (markRegroups).
interface CompareStep {
  t: string;
  a: number;
  b: number;
  how?: string[];
}
// A compare's work budget (COMPARE_WORK_STEPS steps), spent by commonSubsequence, blockOps and markChangedWords.
type CompareBudget = { left: number };
// The longest common subsequence of left and right (same tests two items) as ops in order - {t:'eq',a,b}, {t:'del',a},
// {t:'ins',b} - its common ends taken first, and within each gap the deletions before the insertions. Its table's cells
// are spent from budget (when given); past MAX_DIFF_CELLS or what the budget has left the middle is all deleted and
// inserted (never a wrong match) and the budget is spent out, so the compare pairs nothing more. Pure but for the
// budget.
function commonSubsequence<Item>(
  left: Item[],
  right: Item[],
  same: (first: Item, second: Item) => boolean,
  budget?: CompareBudget,
): CompareStep[] {
  const ops: CompareStep[] = [];
  let start = 0;
  while (start < left.length && start < right.length && same(left[start], right[start])) start++;
  let leftEnd = left.length,
    rightEnd = right.length;
  while (leftEnd > start && rightEnd > start && same(left[leftEnd - 1], right[rightEnd - 1])) {
    leftEnd--;
    rightEnd--;
  }
  for (let i = 0; i < start; i++) ops.push({ t: 'eq', a: i, b: i });
  const leftGap = leftEnd - start,
    rightGap = rightEnd - start;
  if (budget) budget.left -= left.length + right.length; // the ends just walked
  if (leftGap * rightGap > MAX_DIFF_CELLS || (budget && leftGap * rightGap > budget.left)) {
    if (budget && leftGap * rightGap) budget.left = 0;
    for (let i = start; i < leftEnd; i++) ops.push({ t: 'del', a: i, b: -1 });
    for (let j = start; j < rightEnd; j++) ops.push({ t: 'ins', a: -1, b: j });
  } else {
    if (budget) budget.left -= leftGap * rightGap;
    const rowWidth = rightGap + 1,
      table = new Uint32Array((leftGap + 1) * rowWidth);
    for (let i = leftGap - 1; i >= 0; i--)
      for (let j = rightGap - 1; j >= 0; j--)
        table[i * rowWidth + j] = same(left[start + i], right[start + j])
          ? table[(i + 1) * rowWidth + j + 1] + 1
          : Math.max(table[(i + 1) * rowWidth + j], table[i * rowWidth + j + 1]);
    let leftAt = 0,
      rightAt = 0;
    while (leftAt < leftGap && rightAt < rightGap) {
      if (same(left[start + leftAt], right[start + rightAt])) {
        ops.push({ t: 'eq', a: start + leftAt, b: start + rightAt });
        leftAt++;
        rightAt++;
      } else if (table[(leftAt + 1) * rowWidth + rightAt] >= table[leftAt * rowWidth + rightAt + 1]) {
        ops.push({ t: 'del', a: start + leftAt, b: -1 });
        leftAt++;
      } else {
        ops.push({ t: 'ins', a: -1, b: start + rightAt });
        rightAt++;
      }
    }
    for (; leftAt < leftGap; leftAt++) ops.push({ t: 'del', a: start + leftAt, b: -1 });
    for (; rightAt < rightGap; rightAt++) ops.push({ t: 'ins', a: -1, b: start + rightAt });
  }
  for (let k = 0; k < left.length - leftEnd; k++) ops.push({ t: 'eq', a: leftEnd + k, b: rightEnd + k });
  return ops;
}
// The words and marks of a text (pure): letters and digits together, every other visible character alone.
function wordsOfText(text: string) {
  return String(text).match(/[\p{L}\p{N}_]+|[^\s\p{L}\p{N}_]/gu) || [];
}
// How alike two texts are, from their words (wordsOfText, found once per block however many blocks it is weighed
// against): twice the words they share over all their words (1 for two empty texts). Pure.
function wordLikeness(left: string[], right: string[]) {
  if (!left.length && !right.length) return 1;
  const counts = new Map<string, number>();
  let shared = 0;
  for (const word of left) counts.set(word, (counts.get(word) || 0) + 1);
  for (const word of right) {
    const count = counts.get(word) || 0;
    if (count) {
      shared++;
      counts.set(word, count - 1);
    }
  }
  return (2 * shared) / (left.length + right.length);
}
// the likeness above which a taken-out block and an added one of the same kind in one gap are one block changed in
// place
const PAIR_LIKENESS = 0.4;

export { PAIR_LIKENESS, commonSubsequence, wordLikeness, wordsOfText };
export type { CompareBudget, CompareStep };
