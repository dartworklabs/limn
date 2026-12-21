// Reading an old map pin must not change its element identity or the editor's selection.
import { isFrac } from './rules-geometry.ts';

function figureBox(box: unknown): box is number[] {
  return (
    isFrac(box) &&
    box[0] >= 0 &&
    box[1] >= 0 &&
    box[2] > 0 &&
    box[3] > 0 &&
    box[0] + box[2] <= 1.000001 &&
    box[1] + box[3] <= 1.000001
  );
}

// Preserve an interior drag through translation and independent scaling of both axes.
// A drag extending outside the original element does not describe a sub-selection.
function moveWithinFigure(from: unknown, to: number[], drag: unknown) {
  if (!figureBox(from) || !figureBox(drag)) return null;
  const offset = [0, 1].map((axis) => (drag[axis] - from[axis]) / from[axis + 2]);
  const extent = [0, 1].map((axis) => drag[axis + 2] / from[axis + 2]);
  if (offset.some((value, axis) => value < -1e-6 || value + extent[axis] > 1.000001)) return null;
  return [to[0] + offset[0] * to[2], to[1] + offset[1] * to[3], extent[0] * to[2], extent[1] * to[3]];
}

function uniqueFigurePage(root: string, pages: PageImage[]) {
  const at = pages.findIndex((page) => page.figure === root);
  return at >= 0 && !pages.some((page, index) => index !== at && page.figure === root) ? at + 1 : null;
}

// A figure's root id follows it across page reorders. An independently located ancestor
// can also follow a subtree moved to another figure. Never guess from the old page number.
function figureProbe(pin: Pin, pages: PageImage[], peers: Pin[]) {
  const element = pin.el;
  if (!element || !Array.isArray(element.path) || !element.path[0] || element.path.at(-1) !== element.id) return null;
  const box = figureBox(element.frac) ? element.frac : figureBox(pin.frac) ? pin.frac : null;
  const root = uniqueFigurePage(element.path[0], pages);
  const ancestors = new Map(element.path.slice(0, -1).map((id, depth) => [id, depth]));
  let nearest = -1;
  let parent: Pin | undefined;
  for (const other of peers) {
    if (!other.el || !other.mark_page || !figureBox(other.mark) || !pages[other.mark_page - 1]?.figure) continue;
    const depth = ancestors.get(other.el.id);
    if (depth === undefined || depth <= nearest || !pin.pdf_build || other.pdf_build !== pin.pdf_build) continue;
    nearest = depth;
    parent = other;
  }
  if (parent?.mark_page && parent.mark && parent.el) {
    return { page: parent.mark_page, box: moveWithinFigure(parent.el.frac, parent.mark, box), parent: parent.mark };
  }
  if (root) return { page: root, box, parent: null };
  // A renamed root with a distinctive unchanged title suggests a page only.
  const label = element.label?.trim();
  if (element.path.length === 1 && label && new Set(label.match(/[\p{L}\p{N}]/gu)).size >= 6) {
    const index = pages.findIndex((image) => image.title?.trim() === label);
    if (index >= 0 && !pages.slice(index + 1).some((image) => image.title?.trim() === label))
      return { page: index + 1, box: null, parent: null };
  }
  return null;
}

// A pick snippet numbers each source line. Check both stored boundaries on the chosen
// shape's lines. A truncated ladder or the same statement elsewhere does not suffice.
function figureSource(anchor: PinAnchor | undefined, answer: PickAnswer) {
  if (!anchor || !answer.snippet || !answer.lo || !answer.hi || anchor.head.length < 12) return false;
  const lines = answer.snippet.split('\n');
  const at = (index: number) =>
    lines[index]
      ?.replace(/^\s*\d+  /, '')
      .trim()
      .replace(/\s+/g, ' ');
  return at(anchor.head_off) === anchor.head && at(answer.hi - answer.lo - anchor.tail_off) === anchor.tail;
}

// Confirm a renamed element from its map metadata. Parts like "Rect" and component
// implementations repeat throughout a figure, so neither can identify a shape on its own.
function figureSelection(pin: Pin, answer: PickAnswer, root: string) {
  const old = pin.el;
  if (!old || typeof old.id !== 'string' || !Array.isArray(old.path) || !answer.el || answer.rival) return null;
  const matches = new Map<string, number[]>();
  for (const candidate of [answer.el, ...(answer.levels || []).map((rung) => rung.el)]) {
    if (
      !candidate ||
      typeof candidate.id !== 'string' ||
      !Array.isArray(candidate.path) ||
      !figureBox(candidate.frac) ||
      candidate.path?.[0] !== root ||
      candidate.path.at(-1) !== candidate.id
    )
      continue;
    if (candidate.id !== old.id) {
      if (!old.part || old.part !== candidate.part || candidate.path.length < 2 || old.path.length < 2) continue;
      const named = old.label?.trim();
      if (named) {
        if (named !== candidate.label?.trim() || named === old.part || named === old.id) continue;
      } else {
        if (candidate !== answer.el || candidate.label || !figureSource(pin.anchor, answer)) continue;
      }
      // Refactoring a drawing helper changes the parent path. An unchanged,
      // distinctive leaf and label can corroborate the hit in the same figure.
      const leaf = old.id.split('/').at(-1);
      const stable =
        old.path[0] === root &&
        named &&
        leaf &&
        leaf === candidate.id.split('/').at(-1) &&
        leaf !== old.part &&
        new Set(leaf.match(/[a-zA-Z]/g)).size >= 5 &&
        new Set(named.match(/[\p{L}\p{N}]/gu)).size >= 5;
      if (
        !stable &&
        (candidate.path.length !== old.path.length ||
          (candidate.path.at(-2) !== old.path.at(-2) && (!old.impl || old.impl.file !== candidate.impl?.file)))
      )
        continue;
    }
    matches.set(candidate.id, moveWithinFigure(old.frac, candidate.frac, pin.frac) ?? candidate.frac);
  }
  return matches.size === 1 ? [...matches.values()][0] : null;
}

export { uniqueFigurePage, figureBox, figureProbe, figureSelection };
