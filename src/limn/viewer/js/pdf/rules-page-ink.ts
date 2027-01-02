/** Read what is drawn on a page from a small grid of its ink: the separate drawn parts, and where a stretch is blank. */

/** A rectangle on the page as shown, in points from its top left. */
interface Area {
  left: number;
  top: number;
  right: number;
  bottom: number;
}
/** A page's ink: `width` x `height` cells of `cell` points each, row by row, 1 where something is printed. */
interface InkGrid {
  width: number;
  height: number;
  cell: number;
  dark: Uint8Array;
}

/** The rectangle round all the given ones. */
function areaAround(areas: readonly Area[]): Area {
  const around = { left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity };
  for (const { left, top, right, bottom } of areas) {
    around.left = Math.min(around.left, left);
    around.top = Math.min(around.top, top);
    around.right = Math.max(around.right, right);
    around.bottom = Math.max(around.bottom, bottom);
  }
  return around;
}

/** The rectangles round each connected piece of ink, touching corners included. Runs of dark cells are joined to those
 * of the row above, so the work grows with the grid and not with the shapes on it. Pure. */
function drawnParts({ width, height, cell, dark }: InkGrid): Area[] {
  const parent: number[] = [];
  const boxes: Area[] = [];
  const rootOf = (run: number) => {
    let root = run;
    while (parent[root] !== root) root = parent[root] = parent[parent[root]];
    return root;
  };
  let above: { from: number; to: number; run: number }[] = [];
  for (let y = 0; y < height; y++) {
    const runs: typeof above = [];
    let place = 0;
    for (let x = 0; x < width; x++) {
      if (!dark[y * width + x]) continue;
      const from = x;
      while (x < width && dark[y * width + x]) x++;
      const run = parent.length;
      parent.push(run);
      boxes.push({ left: from, top: y, right: x, bottom: y + 1 });
      runs.push({ from, to: x, run });
      while (place < above.length && above[place].to < from) place++;
      for (let i = place; i < above.length && above[i].from <= x; i++) {
        const one = rootOf(above[i].run),
          other = rootOf(run);
        if (one === other) continue;
        parent[other] = one;
        boxes[one] = areaAround([boxes[one], boxes[other]]);
      }
    }
    above = runs;
  }
  return boxes.flatMap(({ left, top, right, bottom }, run) =>
    parent[run] === run ? [{ left: left * cell, top: top * cell, right: right * cell, bottom: bottom * cell }] : [],
  );
}

/** The cells an area covers, kept on the grid. */
function cellsOf({ width, height, cell }: InkGrid, area: Area) {
  const within = (value: number, most: number) => Math.min(most, Math.max(0, value));
  return {
    left: within(Math.floor(area.left / cell), width),
    right: within(Math.ceil(area.right / cell), width),
    top: within(Math.floor(area.top / cell), height),
    bottom: within(Math.ceil(area.bottom / cell), height),
  };
}

/** The rectangle round the ink inside an area, or null where it is blank. Pure. */
function inkWithin(grid: InkGrid, area: Area): Area | null {
  const cells = cellsOf(grid, area);
  const found = { left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity };
  for (let y = cells.top; y < cells.bottom; y++) {
    for (let x = cells.left; x < cells.right; x++) {
      if (!grid.dark[y * grid.width + x]) continue;
      found.left = Math.min(found.left, x);
      found.right = Math.max(found.right, x + 1);
      found.top = Math.min(found.top, y);
      found.bottom = y + 1;
    }
  }
  if (found.right < 0) return null;
  const { cell } = grid;
  return {
    left: found.left * cell,
    top: found.top * cell,
    right: found.right * cell,
    bottom: found.bottom * cell,
  };
}

/** The stretches of an area from top to bottom that hold ink, each as its top and bottom. Pure. */
function inkBands(grid: InkGrid, area: Area): { top: number; bottom: number }[] {
  const cells = cellsOf(grid, area);
  const bands: { top: number; bottom: number }[] = [];
  let start = -1;
  for (let y = cells.top; y <= cells.bottom; y++) {
    let inked = false;
    for (let x = cells.left; y < cells.bottom && x < cells.right && !inked; x++)
      inked = !!grid.dark[y * grid.width + x];
    if (inked && start < 0) start = y;
    if (!inked && start >= 0) {
      bands.push({ top: start * grid.cell, bottom: y * grid.cell });
      start = -1;
    }
  }
  return bands;
}

/** The grid with the given areas blank. Pure. */
function withoutInk(grid: InkGrid, areas: readonly Area[]): InkGrid {
  const dark = grid.dark.slice();
  for (const area of areas) {
    const { left, right, top, bottom } = cellsOf(grid, area);
    for (let y = top; y < bottom; y++) dark.fill(0, y * grid.width + left, y * grid.width + right);
  }
  return { ...grid, dark };
}

export { areaAround, drawnParts, inkBands, inkWithin, withoutInk };
export type { Area, InkGrid };
