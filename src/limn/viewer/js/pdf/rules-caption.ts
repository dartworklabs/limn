/** Find on a page the captions of its figures and tables and the numbers of its equations: what a reference means. */
import { KIND_WORDS, NUMBER, PARTICLE, ROMAN, isCapital, labelOf, matchAt, type ObjectKind } from './rules-mention.ts';

/** One piece of a printed line in the page's own frame, in points from the top left, its baseline at `base`. `turn` is
 * the direction it runs in on the screen, in degrees: 0 for upright text. `text` is folded, `printed` is not. */
interface PageRow {
  text: string;
  printed: string;
  left: number;
  right: number;
  base: number;
  size: number;
  turn: number;
}
/** A column of body text. */
interface Column {
  left: number;
  right: number;
}
/** What stands at a caption or an equation's number: the row it starts on, its label and the number as printed. `sure`
 * tells a form only a caption has from one that a sentence can open with, too: a title or a full stop behind the number.
 * `form` is how the name is printed, its word and the marks round its number, which a document's captions have in
 * common. `end` is where the number ends in the row's text. `parts` are the rows of the numbers (4a), (4b) and (4c) where
 * the target is the equation 4 that they make up and that prints no number of its own. */
interface PageTarget {
  row: number;
  kind: ObjectKind;
  label: string;
  printed: string;
  sure: boolean;
  form: string;
  end: number;
  parts?: readonly number[];
}

const OPENING = '<[(【〈《「『{';
const CLOSING = '>])】〉》」』}';
const START = new RegExp(
  '^ ?(?<open>[' + OPENING + ']) ?|^ ?', // an opening [ stands for itself between the brackets
  'u',
);
const NAMED = new RegExp(
  KIND_WORDS + '\\.? ?(?:(?<number>' + NUMBER + ')(?<part>[a-z](?![\\p{L}\\p{N}]))?|(?<roman>' + ROMAN + '))',
  'uy',
);
const SENTENCE = new RegExp('^ ?(?:' + PARTICLE + '|(?:참조|참고|같이)(?![\\p{L}\\p{N}]))', 'u');
const SAYS_AFTER_BRACKET = /^(?:[\p{L}\p{N}.,;:)]| ?(?:은|는|을|를|과|와|의|에|에서|참조|참고)(?![\p{L}\p{N}]))/u;
const CONTINUED = /^[\s.:|(<[-]*(?:continued|cont[.']|cont(?![a-z])|계속|이어서)/u;
const CONTINUED_END = /(?:\(|[-–—] ?)(?:continued|cont(?:['’]?d)?\.?|계속|이어서)\)?\.?$/u;
const LEADERS = /(?:[.·…‥] ?){3,} ?[\divxlc-]{0,8}$/u;
const PAGE_NUMBER = /^[-( ]*(?:\d{1,4}|[ivxlc]{1,7})[-) ]*$/;
const EQUATION_NUMBER = new RegExp('^\\((?<label>' + NUMBER + '[a-z]?)\\)$', 'u');
const EQUATION_END = new RegExp('(?:[.·…‥] ?){3,}\\((?<label>' + NUMBER + '[a-z]?)\\)$', 'u');
// A number that a line of an equation leaves too little room before to stand apart: + l + m (12).
const EQUATION_TAIL = new RegExp('(?<= )\\((?<label>' + NUMBER + '[a-z]?)\\)$', 'u');
const MATH = /[=+∑∫∏<>≤≥≈±\u00d7·∂√∞]/u;
const SIGN = /[=+−∑∫∏<>≤≥≈±\u00d7·∂√∞∈∉\u2282⊆∪\u2229|]/u;
const FUNCTION_WORD =
  /(?<!\p{L})(?:sin|cos|tan|exp|log|lim|sup|inf|max|min|arg|det|var|cov|diag|and|for|otherwise)(?!\p{L})/gu;

/** The end of a row's text, long enough for dot leaders and a number. The patterns that look for them start anew at each
 * dot, so a whole line of dots would cost its length squared. */
function endOf(text: string) {
  return text.trimEnd().slice(-40);
}

/** Whether a text is a part of an equation: it has a sign and no words. */
function isFormula(text: string) {
  return MATH.test(text) && !/\p{L}{3,}|\p{Script=Hangul}{2,}/u.test(text.replace(FUNCTION_WORD, ''));
}

/** How close to its number a text beside it may end, in type sizes: a formula closer than words, which may be a sentence
 * that names an equation. A formula with one word in it, per A(I) or rank M, stands in between. */
function leastGap(text: string) {
  if (isFormula(text)) return 0.3;
  const words = text.replace(FUNCTION_WORD, '').match(/\p{L}{3,}|\p{Script=Hangul}{2,}/gu) ?? [];
  return SIGN.test(text) && words.length <= 1 ? 0.8 : 1.2;
}

/** Whether two rows stand on one line. */
function onOneLine(one: PageRow, other: PageRow) {
  return one.turn === other.turn && Math.abs(one.base - other.base) <= 0.35 * Math.max(one.size, other.size);
}

/** The value a share of the sorted numbers stands below. */
function quantile(values: readonly number[], share: number) {
  const sorted = [...values].sort((one, other) => one - other);
  return sorted[Math.min(sorted.length - 1, Math.floor(share * sorted.length))];
}

/**
 * The columns the page's text is set in, one or two, or none on a page with too little text. Two columns are read from
 * wide rows that end before the page's middle and start after it, with few that cross it. A page whose text fills only
 * one of them has the other opposite it. Pure.
 */
function pageColumns(rows: readonly PageRow[], pageWidth: number): Column[] {
  const wide = rows.filter(
    (row) => row.turn === 0 && row.right - row.left >= 0.25 * pageWidth && row.text.length >= 12,
  );
  if (wide.length < 2) return [];
  const middle = pageWidth / 2;
  const before = wide.filter((row) => row.right <= middle + 6),
    after = wide.filter((row) => row.left >= middle - 6);
  const most = Math.max(before.length, after.length);
  if (most >= 4 && before.length + after.length >= 0.7 * wide.length) {
    const left =
      before.length >= 4
        ? {
            left: quantile(
              before.map((row) => row.left),
              0.1,
            ),
            right: quantile(
              before.map((row) => row.right),
              0.9,
            ),
          }
        : null;
    const right =
      after.length >= 4
        ? {
            left: quantile(
              after.map((row) => row.left),
              0.1,
            ),
            right: quantile(
              after.map((row) => row.right),
              0.9,
            ),
          }
        : null;
    const mirror = (column: Column) => ({ left: pageWidth - column.right, right: pageWidth - column.left });
    const pair = left ? [left, right ?? mirror(left)] : right && [mirror(right), right];
    // The columns of a table that fills the page stand further apart than two columns of text.
    if (pair && pair[1].left - pair[0].right > 0.12 * pageWidth) return [{ left: pair[0].left, right: pair[1].right }];
    if (pair) return pair;
  }
  return [
    {
      left: quantile(
        wide.map((row) => row.left),
        0.1,
      ),
      right: quantile(
        wide.map((row) => row.right),
        0.9,
      ),
    },
  ];
}

/** The column a stretch of a line stands in: the one holding its middle, or all of them together where it crosses the
 * gap between two. */
function columnOf(columns: readonly Column[], left: number, right: number): Column | null {
  if (!columns.length) return null;
  const all = { left: columns[0].left, right: columns[columns.length - 1].right };
  if (columns.length === 1) return all;
  if (left < columns[0].right - 6 && right > columns[1].left + 6) return all;
  return (left + right) / 2 <= (columns[0].right + columns[1].left) / 2 ? columns[0] : columns[1];
}

/** Whether one row stands in the page's other column than another, where what is printed at the same height is another
 * text. */
function isAcross(columns: readonly Column[], row: PageRow, other: PageRow) {
  if (columns.length < 2) return false;
  const [first, second] = columns;
  return (
    (row.right <= second.left - 6 && other.left >= second.left - 6) ||
    (row.left >= first.right + 6 && other.right <= first.right + 6)
  );
}

/** The row right over another that shares some of its width, no further off than 2.6 lines, or null. */
function rowAbove(rows: readonly PageRow[], row: PageRow) {
  let above: PageRow | null = null;
  for (const other of rows) {
    if (other === row || other.turn !== row.turn || other.left >= row.right || other.right <= row.left) continue;
    const drop = row.base - other.base;
    if (drop > 0.6 * row.size && drop <= 2.6 * row.size && (!above || other.base > above.base)) above = other;
  }
  return above;
}

/** The usual distance between two lines of the page's text, in type sizes. */
function linePitch(rows: readonly PageRow[]) {
  const drops = rows.flatMap((row) => {
    const above = row.right - row.left >= 12 * row.size ? rowAbove(rows, row) : null;
    return above && Math.abs(above.size - row.size) <= 0.6 ? [(row.base - above.base) / row.size] : [];
  });
  return drops.length ? quantile(drops, 0.5) : 2.6;
}

/** Whether a row goes on with the paragraph above it: the row over it is as large, no further off than the page's lines
 * are, ends at the paragraph's right edge and starts where this one does. A caption starts anew. */
function goesOn(rows: readonly PageRow[], index: number, pitch: number) {
  const row = rows[index];
  const above = rowAbove(rows, row);
  if (!above || Math.abs(above.size - row.size) > 0.6 || above.right - above.left < 8 * row.size) return false;
  if (row.base - above.base > 1.4 * pitch * row.size) return false;
  let edge = row.right;
  for (const other of rows) {
    if (other.turn !== row.turn || other.left >= row.right || other.right <= row.left) continue;
    if (Math.abs(other.base - row.base) < 8 * row.size && Math.abs(other.size - row.size) <= 0.6)
      edge = Math.max(edge, other.right);
  }
  const inset = row.left - above.left;
  return above.right >= edge - 1.2 * row.size && inset >= -2.2 * row.size && inset <= 2.6 * row.size;
}

/** Whether a row is a line of a list of tables or figures: dot leaders, or a page number at the line's far end with
 * another such line right over or under it. */
function isListed(rows: readonly PageRow[], index: number, starts: ReadonlySet<number>, columns: readonly Column[]) {
  const row = rows[index];
  if (LEADERS.test(endOf(row.text))) return true;
  const numbered = (line: PageRow) =>
    rows.some(
      (other) =>
        other.left > line.right &&
        onOneLine(line, other) &&
        PAGE_NUMBER.test(other.text.trim()) &&
        !isAcross(columns, line, other),
    ) || LEADERS.test(endOf(line.text));
  if (!numbered(row)) return false;
  return [...starts].some((other) => {
    const line = rows[other];
    const distance = Math.abs(line.base - row.base);
    return other !== index && distance > 0 && distance <= 4 * row.size && numbered(line);
  });
}

/** The caption a row has the form of, or null. A caption closes its number with a bracket or a mark, or goes straight to a title;
 * a sentence that opens with the same words goes on with a particle or a verb. */
function captionAt(rows: readonly PageRow[], index: number, columns: readonly Column[]): PageTarget | null {
  const { text, printed } = rows[index];
  const start = START.exec(text);
  const open = start?.groups?.open;
  const found = matchAt(NAMED, text, start?.[0].length ?? 0);
  if (!found?.groups || found.groups.equation) return null;
  const { figure, number, part, roman } = found.groups;
  const end = NAMED.lastIndex;
  const digits = number ? number + (part || '') : roman;
  if (roman && !(isCapital(printed, found.index) && isCapital(printed, end - roman.length))) return null;
  const target = {
    row: index,
    kind: figure ? ('figure' as const) : ('table' as const),
    label: labelOf(digits),
    printed: labelOf(printed.slice(end - digits.length, end)),
    end,
  };
  let rest = text.slice(end);
  if (/^[-.]?\d/.test(rest)) return null;
  let sure = false,
    form = (open ?? '') + printed.slice(found.index, end - digits.length);
  if (open) {
    const close = CLOSING[OPENING.indexOf(open)];
    const closed = /^ ?(.)/u.exec(rest);
    if (closed?.[1] !== close) return null;
    rest = rest.slice(closed[0].length);
    if (SAYS_AFTER_BRACKET.test(rest)) return null;
    // A sentence can end in (표 1), so round brackets alone prove nothing.
    sure = open !== '(';
  } else {
    const mark = /^(?: ?[:|]|\.(?= |$)| ?- (?=[^\s\d]))/u.exec(rest);
    if (mark) {
      rest = rest.slice(mark[0].length);
      form += mark[0];
      sure = mark[0] !== '.';
    } else {
      if (/^[^\s]/u.test(rest) || SENTENCE.test(rest)) return null;
      // A title starts with a capital, a digit or a bracket. "Table 2 shows" is a sentence.
      const title = printed.slice(end).trimStart();
      if (title && !/^[\p{Lu}\p{Lo}\p{N}<"“‘'[]/u.test(title)) return null;
    }
  }
  if (CONTINUED.test(rest) || CONTINUED_END.test(endOf(rest))) return null;
  // "fig.1" alone is a word in a drawing or a file's name. A caption's own word is printed with a capital.
  if (
    !rest.trim() &&
    (!titled(rows, index, columns) ||
      endsParagraph(rows, index) ||
      (/[a-z]/.test(text[found.index]) && !isCapital(printed, found.index)))
  )
    return null;
  return { ...target, sure, form: form.replace(/ /g, '') }; // 그 림 and 그림 are one
}

/** Whether a label alone on its row is the short last line of the paragraph over it: "as we have seen in / Figure 1." The
 * line over it starts at the same edge and is no further off than the page's lines are. */
function endsParagraph(rows: readonly PageRow[], index: number) {
  const row = rows[index];
  const above = rowAbove(rows, row);
  return (
    !!above &&
    Math.abs(above.size - row.size) <= 0.1 * row.size &&
    Math.abs(above.left - row.left) <= 0.3 * row.size &&
    above.right - above.left >= 8 * row.size &&
    /\p{L}{2,} \p{L}/u.test(above.text) &&
    row.base - above.base <= 1.1 * linePitch(rows) * row.size
  );
}

/** Whether a label alone on its row can be a caption: nothing stands beside it in its column, or its title does, a little
 * apart. */
function titled(rows: readonly PageRow[], index: number, columns: readonly Column[]) {
  const row = rows[index];
  const beside = rows.filter(
    (other) =>
      other !== row &&
      onOneLine(row, other) &&
      Math.abs(other.left - row.left) < 40 * row.size &&
      !isAcross(columns, row, other),
  );
  const next = beside.filter((other) => other.left >= row.right);
  if (!beside.length) return true;
  return next.some((other) => other.left - row.right <= 3 * row.size && /\p{L} ?\p{L}/u.test(other.text));
}

/** Which edge of its column a number stands at, or null for neither. */
function numberSide(row: PageRow, column: Column): 'left' | 'right' | null {
  const slack = Math.max(4, 0.6 * row.size);
  if (Math.abs(row.right - column.right) <= slack) return 'right';
  return Math.abs(row.left - column.left) <= slack ? 'left' : null;
}

/** The equation number a row prints, or null: a number in round brackets at the column's right or left edge, apart from
 * the equation on its line, or behind dot leaders. An equation as wide as its column comes close to its number. The head
 * of a table's columns, (1) (2) (3), is none, and neither is the (1) of a list, which words follow. */
function equationAt(rows: readonly PageRow[], index: number, columns: readonly Column[]): PageTarget | null {
  const row = rows[index];
  if (row.turn !== 0) return null;
  const text = row.text.trim();
  const alone = EQUATION_NUMBER.exec(text);
  const tail = alone ? null : EQUATION_TAIL.exec(endOf(text));
  const found =
    alone ?? EQUATION_END.exec(endOf(text)) ?? (tail && isFormula(text.slice(0, -tail[0].length)) ? tail : null);
  if (!found?.groups) return null;
  let side: 'left' | 'right' | null = null;
  for (const at of alone ? ['right', 'left'] : ['right']) {
    const column =
      at === 'right'
        ? columnOf(columns, row.right - row.size, row.right)
        : columnOf(columns, row.left, row.left + row.size);
    if (!column || numberSide(row, column) !== at) continue;
    if (!alone || hasEquation(rows, row, column, at)) side = at;
    if (side) break;
  }
  if (!side) return null;
  const start = row.text.lastIndexOf('(' + found.groups.label + ')') + 1;
  const end = start + found.groups.label.length;
  const printed = labelOf(row.printed.slice(start, end));
  return { row: index, kind: 'equation', label: labelOf(found.groups.label), printed, sure: true, form: '', end };
}

/** Whether an equation stands beside a number that is alone in its row at one edge of the column. */
function hasEquation(rows: readonly PageRow[], row: PageRow, column: Column, side: 'left' | 'right') {
  const right = side === 'right';
  const beside = rows.filter(
    (other) =>
      other !== row &&
      other.turn === row.turn &&
      (right
        ? other.right <= row.left && other.left >= column.left - 6
        : other.left >= row.right && other.right <= column.right + 6),
  );
  const gap = (other: PageRow) => (right ? row.left - other.right : other.left - row.right);
  const line = beside.filter((other) => onOneLine(row, other));
  const crowds = (other: PageRow) => gap(other) < leastGap(other.text) * row.size;
  if (line.some((other) => EQUATION_NUMBER.test(other.text.trim()) || crowds(other))) return false;
  const near = beside.filter((other) => Math.abs(other.base - row.base) <= 1.5 * row.size);
  if (right) return near.some((other) => gap(other) >= 2 * row.size || leastGap(other.text) < 1);
  return (
    near.some((other) => isFormula(other.text)) && !line.some((other) => /\p{L}{3,} \p{L}{2,} \p{L}/u.test(other.text))
  );
}

/** The captions and equation numbers of a page, in the order of its rows. A line of a list of tables or figures is none.
 * Pure. */
function targetsOn(rows: readonly PageRow[], pageWidth: number): PageTarget[] {
  const columns = pageColumns(rows, pageWidth);
  const captions = rows.flatMap((_, index) => captionAt(rows, index, columns) ?? []);
  const starts = new Set(captions.map((target) => target.row));
  const pitch = captions.length ? linePitch(rows) : 0;
  const kept = captions.filter(
    (target) => !isListed(rows, target.row, starts, columns) && !goesOn(rows, target.row, pitch), //
  );
  // Of two with one name on a page, the one punctuated unlike the page's other captions is a sentence at a page's top.
  const alike = (target: PageTarget) => kept.filter((other) => other.form === target.form).length;
  const own = kept.filter((target) =>
    kept.every(
      (other) => other.kind !== target.kind || other.label !== target.label || alike(other) <= alike(target), //
    ),
  );
  const equations = rows.flatMap((_, index) => equationAt(rows, index, columns) ?? []);
  return [...own, ...equations, ...wholeEquations(equations)].sort((one, other) => one.row - other.row);
}

/** The equations that a page prints only in parts: (4a), (4b) and (4c) are the equation 4 that a text names. */
function wholeEquations(equations: readonly PageTarget[]): PageTarget[] {
  const groups = new Map<string, PageTarget[]>();
  for (const target of equations) {
    if (!/\d[a-z]$/.test(target.label)) continue;
    const whole = target.label.slice(0, -1);
    groups.set(whole, [...(groups.get(whole) ?? []), target]);
  }
  return [...groups].flatMap(([label, parts]) => {
    const letters = new Set(parts.map((part) => part.label));
    if (letters.size < 2 || letters.size < parts.length || equations.some((target) => target.label === label))
      return [];
    const [first] = parts;
    return [{ ...first, label, printed: first.printed.slice(0, -1), parts: parts.map((part) => part.row) }];
  });
}

/** The caption among those with one name that the name stands for, or null where nothing tells them apart. A sentence at
 * a page's top can open like a caption, so the form that most captions have is the right one. A surer form decides
 * between two as frequent, and nothing is chosen against it. */
function likeliest<Target extends PageTarget>(
  targets: readonly Target[],
  uses: ReadonlyMap<string, number>,
): Target | null {
  if (targets.length === 1) return targets[0];
  // An equation in parts goes on over a page's end: it is named where it begins, and not where a number is its own.
  const single = targets.filter((target) => !target.parts);
  if (!single.length) return targets[0];
  if (single.length < targets.length) return likeliest(single, uses);
  const count = (target: Target) => uses.get(target.kind + target.form) ?? 0;
  const most = targets.reduce((least, target) => Math.max(least, count(target)), 0);
  const usual = targets.filter((target) => count(target) === most),
    sure = targets.filter((target) => target.sure);
  const fitting = sure.length ? usual.filter((target) => target.sure) : usual;
  return fitting.length === 1 ? fitting[0] : null;
}

/** The targets by kind and label, for chooseTarget: under each label the one it stands for, or null where more than one
 * fits. Pure. */
function nameTargets<Target extends PageTarget>(targets: readonly Target[]) {
  const uses = new Map<string, number>(),
    groups = new Map<string, Target[]>();
  for (const target of targets) {
    const form = target.kind + target.form,
      name = target.kind + ' ' + target.label;
    uses.set(form, (uses.get(form) ?? 0) + 1);
    const group = groups.get(name);
    if (group) group.push(target);
    else groups.set(name, [target]);
  }
  return new Map([...groups].map(([name, group]) => [name, likeliest(group, uses)]));
}

/** The target that the first of the labels with any stands for, or null. Pure. */
function chooseTarget<Target>(
  named: ReadonlyMap<string, Target | null>,
  kind: ObjectKind,
  labels: readonly string[],
): Target | null {
  for (const label of labels) {
    const target = named.get(kind + ' ' + label);
    if (target !== undefined) return target;
  }
  return null;
}

export {
  FUNCTION_WORD,
  MATH,
  chooseTarget,
  columnOf,
  goesOn,
  linePitch,
  nameTargets,
  numberSide,
  onOneLine,
  pageColumns,
  targetsOn,
};
export type { Column, PageRow, PageTarget };
