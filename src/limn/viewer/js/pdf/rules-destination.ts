/** Tell which figure, table or equation a link's destination stands for. */
import { chooseTarget, columnOf, nameTargets, pageColumns } from './rules-caption.ts';
import type { PageRow, PageTarget } from './rules-caption.ts';
import type { ObjectKind } from './rules-mention.ts';

/** The kind a destination's name gives, or null: hyperref, caption and cleveref write figure.2, figure.caption.3,
 * subfigure.1.2, table.1 and equation.2.4; Pandoc and Quarto write the label, fig:flow or tbl-cases. Pure. */
function destinationKind(name: string | undefined): ObjectKind | null {
  const found = /^(?:(sub)?(figure|table)\*?\.|(?:sub)?equation(?:group)?\*?\.|ams\.|(fig|tab|tbl|eqn?)[:-])/i.exec(
    name ?? '',
  );
  if (!found) return null;
  const word = (found[2] || found[3] || 'equation').toLowerCase();
  return word.startsWith('fig') ? 'figure' : word.startsWith('t') ? 'table' : 'equation';
}

/** Whether a destination's name tells that it is something else: hyperref writes a counter and its number, section.2,
 * cite.key and theorem.4. What is printed beside such a link names nothing of its own. Pure. */
function isOtherObject(name: string | undefined) {
  return /^[a-z]+\*?\.[^ ]/i.test(name ?? '') && !destinationKind(name);
}

/**
 * The target on its page that a link means, or null. `labels` is what the link's own text names and settles it: a page
 * without that label is no answer. Where two lines open with it, or without labels, the first target at or below the
 * destination in its column is meant, since a destination stands at the top of its float. `point` is in points from the
 * page's top left, and its x is null where the destination gives none. Pure.
 */
function destinationTarget(
  rows: readonly PageRow[],
  targets: readonly PageTarget[],
  kind: ObjectKind,
  labels: readonly string[] | null,
  point: { x: number | null; y: number } | null,
  width: number,
): PageTarget | null {
  const only = labels && chooseTarget(nameTargets(targets), kind, labels);
  if (only || !point) return only;
  const label = labels?.find((wanted) => targets.some((target) => target.kind === kind && target.label === wanted));
  if (labels && label === undefined) return null;
  const columns = pageColumns(rows, width);
  const { x, y } = point;
  const below = targets
    .filter((target) => {
      const row = rows[target.row];
      if (target.kind !== kind || (label !== undefined && target.label !== label)) return false;
      if (row.turn !== 0 || row.base < y - 0.3 * row.size) return false;
      const column = columnOf(columns, row.left, row.right);
      return x === null || !column || (x >= column.left - 2 * row.size && x <= column.right + row.size);
    })
    .sort((one, other) => rows[one.row].base - rows[other.row].base);
  const [first, second] = below;
  if (!first) return null;
  // Two captions on one line belong to one float: the place alone does not tell them apart.
  return second && Math.abs(rows[first.row].base - rows[second.row].base) < rows[first.row].size ? null : first;
}

export { destinationKind, destinationTarget, isOtherObject };
