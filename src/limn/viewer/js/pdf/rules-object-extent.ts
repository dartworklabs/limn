/** Tell which part of a page is the figure, the table or the equation that a caption or a number stands at. */
import {
  FUNCTION_WORD,
  MATH,
  columnOf,
  goesOn,
  linePitch,
  numberSide,
  onOneLine,
  pageColumns,
} from './rules-caption.ts';
import type { Column, PageRow, PageTarget } from './rules-caption.ts';
import { areaAround, drawnParts, inkBands, inkWithin, withoutInk } from './rules-page-ink.ts';
import type { Area, InkGrid } from './rules-page-ink.ts';

/** A numbered object on its page: all of it with its caption or number, or null where the page does not tell; the lines
 * of the caption or the number alone; and for an equation the blank stretch between it and its number, which a narrow
 * card may leave out. */
interface ObjectExtent {
  area: Area | null;
  marked: Area[];
  blank: Column | null;
}
type Side = 'above' | 'below';
/** A caption with its lines, and the width its object may take. */
interface CaptionBlock {
  target: PageTarget;
  area: Area;
  lines: Area[];
  size: number;
  span: Column;
}
/** A page sorted into what the rules look at: its text, the rows that belong to body text, what is drawn besides text
 * and the captions. */
interface PageLayout {
  rows: readonly PageRow[];
  prose: ReadonlySet<PageRow>;
  margin: ReadonlySet<PageRow>;
  parts: Area[];
  captions: CaptionBlock[];
  height: number;
  /** The usual distance of two lines of its text, in em. */
  pitch: number;
}
/** The room on one side of a caption, up to body text, another caption or the page's end, and what stands in it.
 * `rival` is the caption that ends it, and `open` says that only the page's end does. */
interface Room {
  side: Side;
  limit: number;
  parts: Area[];
  rows: PageRow[];
  rival: CaptionBlock | null;
  open: boolean;
}

const NOTE = /^(?:\*|※|†|‡|notes?\b|sources?\b|주 ?\d{0,2} ?[).:]|주석|자료|출처|비고)/u;
/** A note that a raised letter opens: aHere is the first. */
const LETTERED_NOTE = /^[a-z]\p{Lu}/u;
const PART_LABEL = /^\(?[a-z가-힣]\)/u;

/** The rectangle a row of text takes. */
function rowArea({ left, right, base, size }: PageRow): Area {
  return { left, right, top: base - 0.95 * size, bottom: base + 0.28 * size };
}
function across(one: Column, other: Column) {
  return Math.min(one.right, other.right) - Math.max(one.left, other.left);
}
function contains(outer: Area, inner: Area, slack: number) {
  return (
    inner.left >= outer.left - slack &&
    inner.right <= outer.right + slack &&
    inner.top >= outer.top - slack &&
    inner.bottom <= outer.bottom + slack
  );
}

/** The middle of a stretch. */
function middle({ left, right }: Column) {
  return (left + right) / 2;
}

/** The rows of a caption: the one it starts on, the title beside its label or centred under it, and each line it runs on
 * to. */
function captionRows(rows: readonly PageRow[], target: PageTarget, starts: ReadonlySet<PageRow>, pitch: number) {
  const first = rows[target.row];
  const block = [first];
  // A label set apart from its title: <표 1-2>   제목.
  const title = rows.find(
    (row) =>
      row !== first && onOneLine(first, row) && row.left >= first.right && row.left - first.right <= 3 * first.size,
  );
  const bare = !first.text.slice(target.end).replace(/[^\p{L}\p{N}]/gu, '');
  if (title && bare) block.push(title);
  // A fraction or a sum in a caption's first line can break it into pieces that nearly touch.
  for (let end = first.right; !bare;) {
    const piece = rows.find(
      (row) =>
        !block.includes(row) &&
        row.right > end &&
        onOneLine(first, row) &&
        Math.abs(row.left - end) <= first.size &&
        Math.abs(row.size - first.size) <= 0.4,
    );
    if (!piece) break;
    block.push(piece);
    end = piece.right;
  }
  let last = areaAround(block.map(rowArea)),
    base = first.base;
  for (let count = 0; count < 12; count++) {
    const under = rows
      .filter(
        (row) =>
          row.turn === first.turn &&
          row.base - base > 0.6 * first.size &&
          row.base - base <= Math.max(1.5, 1.1 * pitch) * first.size &&
          across(row, last) > 0,
      )
      .sort((one, other) => one.base - other.base);
    const next = under.filter((row) => onOneLine(under[0], row));
    const [row] = next;
    // Several pieces on a line are a table's cells.
    if (next.length !== 1 || starts.has(row) || Math.abs(row.size - first.size) > 0.4) break;
    // TABLE I over its title: both are set to one middle, or a table's to one left edge.
    const centred = Math.abs(middle(row) - middle(last)) <= first.size;
    const flush = target.kind === 'table' && Math.abs(row.left - last.left) <= 0.5 * first.size;
    const titles = bare && block.length === 1 && (centred || flush);
    // A wrapped line is full, so the line after it is no longer. In a narrow box it starts where that one did.
    const full = last.right - last.left >= (Math.abs(row.left - last.left) <= 0.5 * first.size ? 8 : 16) * first.size;
    const aligned = row.left >= last.left - 0.5 * first.size || centred; // else a text under a centred caption
    const wraps = full && aligned && row.right <= last.right + first.size && row.left >= last.left - 2 * first.size;
    if (!wraps && !(titles && /\p{L}{2}/u.test(row.text))) break;
    block.push(row);
    base = row.base;
    last = rowArea(row);
  }
  return block;
}

/** The lines of text in the page's top and bottom margin: a running title or a page number, apart from the rest. */
function marginRows(rows: readonly PageRow[], parts: readonly Area[], height: number) {
  const margin = new Set<PageRow>();
  const solid = parts.filter((part) => part.bottom - part.top > 3);
  for (const atTop of [true, false]) {
    const outward = rows
      .filter((row) => row.turn === 0 && (atTop ? row.base < 0.12 * height : row.base > 0.9 * height))
      .sort((one, other) => (atTop ? one.base - other.base : other.base - one.base));
    const [edge] = outward;
    if (!edge) continue;
    const line = outward.filter((row) => onOneLine(edge, row));
    const { top, bottom } = areaAround(line.map(rowArea));
    const others = [...rows.filter((row) => !line.includes(row)).map(rowArea), ...solid];
    const apart = others.every((other) =>
      atTop ? other.top >= bottom + 0.6 * edge.size : other.bottom <= top - 0.6 * edge.size,
    );
    if (apart) for (const row of line) margin.add(row);
  }
  return margin;
}

/** Whether a row is one of three or more lines in a row set to the same two edges, as text beside a figure is. */
function isJustified(rows: readonly PageRow[], row: PageRow, pitch: number) {
  if (row.right - row.left < 14 * row.size) return false;
  const stack = rows
    .filter((other) => other.turn === 0 && Math.abs(other.left - row.left) <= 0.5 * row.size)
    .sort((one, other) => one.base - other.base);
  const place = stack.indexOf(row);
  /** How many lines next to the row on one side are set like it. */
  const alike = (step: number) => {
    let count = 0;
    for (let at = place + step; at >= 0 && at < stack.length; at += step) {
      const drop = Math.abs(stack[at].base - stack[at - step].base);
      if (drop > 1.3 * pitch * row.size || Math.abs(stack[at].right - row.right) > 0.7 * row.size) break;
      if (stack[at].text.trim().split(' ').length < 4) break;
      count++;
    }
    return count;
  };
  return row.text.trim().split(' ').length >= 4 && alike(1) + alike(-1) >= 2;
}

/** The edge of a paragraph set beside a caption on one side of it, or null: of the lines near the caption that end before
 * it, or start behind it, three or more meet one edge. */
function besideEdge(rows: readonly PageRow[], caption: Area, size: number, side: 'left' | 'right') {
  const edges = rows.flatMap((row) => {
    const { left, right, top, bottom } = rowArea(row);
    const near = bottom > caption.top - 8 * size && top < caption.bottom + 8 * size && right - left >= 8 * size;
    if (!near || row.text.trim().split(' ').length < 3) return [];
    if (side === 'left') return right <= caption.left ? [right] : [];
    return left >= caption.right ? [left] : [];
  });
  const met = edges.filter((edge) => edges.filter((other) => Math.abs(other - edge) <= 0.5 * size).length >= 3);
  if (!met.length) return null;
  return side === 'left' ? Math.max(...met) : Math.min(...met);
}

/** The rows of body text: long lines, lines set to one width, and the lines that go on from one. What a drawn frame
 * holds is none. */
function proseRows(rows: readonly PageRow[], frames: readonly Area[], columns: readonly Column[], pitch: number) {
  const prose = new Set<PageRow>();
  /** Whether another cell stands beside a row. A bullet, a number or a line number is none. */
  const inCells = (row: PageRow, column: Column) =>
    rows.some(
      (other) =>
        other !== row &&
        onOneLine(row, other) &&
        across(other, column) > 0 &&
        (other.text.match(/\p{L}/gu)?.length ?? 0) >= 2,
    );
  const celled: PageRow[] = [];
  /** Whether a row is a further line of a cell that others stand to the left of: a column of descriptions. */
  const goesOnInCell = (row: PageRow, column: Column) =>
    row.left > column.left + 3 * row.size &&
    celled.some(
      (other) =>
        other.base < row.base &&
        row.base - other.base <= 1.3 * pitch * row.size &&
        Math.abs(other.left - row.left) <= 0.3 * row.size,
    );
  const order = rows.map((row, index) => ({ row, index })).sort((one, other) => one.row.base - other.row.base);
  for (const { row, index } of order) {
    const column = row.turn === 0 ? columnOf(columns, row.left, row.right) : null;
    if (!column) continue;
    if (inCells(row, column) || goesOnInCell(row, column)) {
      celled.push(row);
      continue;
    }
    if (frames.some((frame) => contains(frame, rowArea(row), 2))) continue;
    const letters = row.text.match(/\p{L}/gu)?.length ?? 0;
    const long =
      letters >= 16 && (row.right - row.left >= 0.6 * (column.right - column.left) || isJustified(rows, row, pitch));
    const above = [...prose].some(
      (other) => other.base < row.base && row.base - other.base <= 1.5 * pitch * row.size && across(other, row) > 0,
    );
    if (long || (above && letters >= 2 && goesOn(rows, index, pitch))) prose.add(row);
  }
  return prose;
}

/** Sort a page into text, body text, drawn parts and captions. */
function layoutOf(
  rows: readonly PageRow[],
  grid: InkGrid,
  targets: readonly PageTarget[],
  width: number,
  height: number,
): PageLayout {
  const columns = pageColumns(rows, width);
  const pitch = linePitch(rows);
  const named = targets.filter((target) => target.kind !== 'equation' && rows[target.row].turn === 0);
  const starts = new Set(named.map((target) => rows[target.row]));
  const blocks = named.map((target) => ({ target, block: captionRows(rows, target, starts, pitch) }));
  // A caption set tight against its table touches the frame. Without its letters the frame starts where it is drawn.
  const drawing = withoutInk(
    grid,
    blocks.flatMap(({ block }) => block.map((row) => ({ ...rowArea(row), bottom: row.base + 0.22 * row.size }))),
  );
  const texts = rows.filter((row) => row.turn === 0).map(rowArea);
  const parts = drawnParts(drawing).filter(
    (part) =>
      Math.max(part.right - part.left, part.bottom - part.top) >= 4 &&
      // A page's own frame, or a band across it from edge to edge, belongs to no object on it.
      !(part.right - part.left > 0.85 * width && part.bottom - part.top > 0.85 * height) &&
      !(part.left < 0.02 * width && part.right > 0.98 * width) &&
      !texts.some((text) => contains(text, part, 2)),
  );
  const frames = parts.filter((part) => part.right - part.left >= 40 && part.bottom - part.top >= 14);
  const taken = new Set(blocks.flatMap(({ block }) => block));
  const rest = rows.filter((row) => row.turn === 0 && !taken.has(row));
  const prose = proseRows(rest, frames, columns, pitch);
  const margin = marginRows(rest, parts, height);
  const ruled = (part: Area) =>
    part.bottom - part.top <= 3 &&
    part.right - part.left >= 0.4 * width &&
    [...margin].some((row) => {
      const { top, bottom } = rowArea(row);
      return part.top <= bottom + 1.2 * row.size && part.bottom >= top - 1.2 * row.size;
    });
  const captions = blocks.map(({ target, block }): CaptionBlock => {
    const lines = block.map(rowArea);
    const area = areaAround(lines);
    const span = { ...(columnOf(columns, area.left, area.right) ?? { left: 0.04 * width, right: 0.96 * width }) };
    // What stands beside the caption bounds its object: text a figure is set into, or another object's caption.
    const { size } = block[0];
    span.left = Math.max(span.left, besideEdge(rest, area, size, 'left') ?? span.left);
    span.right = Math.min(span.right, besideEdge(rest, area, size, 'right') ?? span.right);
    for (const row of [...prose, ...taken]) {
      const other = rowArea(row);
      if (block.includes(row) || other.bottom <= area.top || other.top >= area.bottom) continue;
      const share = taken.has(row) ? 0.5 : 0;
      if (other.right <= area.left) span.left = Math.max(span.left, other.right + share * (area.left - other.right));
      else if (other.left >= area.right)
        span.right = Math.min(span.right, other.left - share * (other.left - area.right));
    }
    return { target, area, lines, size, span };
  });
  return { rows: rest, prose, margin, parts: parts.filter((part) => !ruled(part)), captions, height, pitch };
}

function opposite(side: Side): Side {
  return side === 'below' ? 'above' : 'below';
}
/** How far from the caption a rectangle starts and ends, on a side of it. */
function reachOf(caption: CaptionBlock, side: Side, area: Area) {
  return side === 'below'
    ? { near: area.top - caption.area.bottom, far: area.bottom - caption.area.bottom }
    : { near: caption.area.top - area.bottom, far: caption.area.top - area.top };
}

/** The room on one side of a caption. */
function roomBeside(layout: PageLayout, caption: CaptionBlock, side: Side): Room {
  const { span } = caption;
  let limit = side === 'below' ? layout.height - caption.area.bottom : caption.area.top;
  let rival: CaptionBlock | null = null,
    open = true;
  const meets = (area: Area) => across(area, span) > 0.1 * Math.min(area.right - area.left, span.right - span.left);
  for (const row of [...layout.prose, ...layout.margin]) {
    const area = rowArea(row);
    const { near } = reachOf(caption, side, area);
    if (near <= -0.5 * caption.size || near >= limit || !meets(area)) continue;
    limit = Math.max(0, near);
    open = layout.margin.has(row);
  }
  for (const other of layout.captions) {
    if (other === caption || !meets(other.area)) continue;
    const { near } = reachOf(caption, side, other.area);
    if (near >= 0 && near < limit) {
      limit = near;
      rival = other;
      open = false;
    }
  }
  const inside = (area: Area) => {
    const { near, far } = reachOf(caption, side, area);
    return (
      near >= -2 &&
      far <= limit + 2 &&
      across(area, span) >= 0.3 * Math.min(area.right - area.left, span.right - span.left)
    );
  };
  const parts = layout.parts.filter(inside);
  const rows = layout.rows.filter((row) => !layout.margin.has(row) && !layout.prose.has(row) && inside(rowArea(row)));
  return { side, limit, parts, rows, rival, open };
}

/** The lines of a room that are set in several pieces, as a table's rows are. */
function celledRows(rows: readonly PageRow[]) {
  return rows.filter((row) => rows.some((other) => other !== row && onOneLine(row, other)));
}

/** Whether a room holds something the caption can be of, close enough to it: for a figure a drawing, for a table rules, a
 * picture or lines of cells. */
function holds(caption: CaptionBlock, room: Room) {
  const { size } = caption;
  const large = room.parts.filter((part) => Math.max(part.right - part.left, part.bottom - part.top) >= 3 * size);
  const cells = caption.target.kind === 'table' ? celledRows(room.rows) : [];
  const near = Math.min(
    ...[...room.parts, ...room.rows.map(rowArea)].map((area) => reachOf(caption, room.side, area).near),
  );
  if (near > 6 * size) return false;
  if (caption.target.kind === 'table')
    return large.some((part) => part.right - part.left >= 3 * size) || cells.length >= 4;
  if (!large.length) return false;
  const around = areaAround(large);
  return around.right - around.left >= 3 * size && around.bottom - around.top >= 1.5 * size;
}

/** The rooms a caption's object may be in, the likelier first, and whether the first of several may be taken. A figure
 * stands over its caption and a table under it. The other side counts only close to the caption, and not where the usual
 * one ends with the page soon: the object may be on the next page. Where both hold something and the other side is far
 * closer, a line of text before the usual one's settles it, and else only the captions around do. */
function likelyRooms(layout: PageLayout, caption: CaptionBlock): { rooms: Room[]; sure: boolean } {
  const [usual, other] = (
    caption.target.kind === 'figure' ? (['above', 'below'] as const) : (['below', 'above'] as const)
  ).map((side) => roomBeside(layout, caption, side));
  const { size } = caption;
  const near = (room: Room, areas: readonly Area[]) =>
    Math.min(...areas.map((area) => reachOf(caption, room.side, area).near));
  const gap = (room: Room) => {
    const cells = celledRows(room.rows);
    return near(room, [
      ...room.parts.filter((part) => part.right - part.left >= 3 * size),
      ...(cells.length >= 4 ? cells.map(rowArea) : []),
    ]);
  };
  const second = holds(caption, other) && gap(other) <= 2.5 * size ? [other] : [];
  // A caption with nothing under it at a page's end may have its object on the next page.
  const atPageEnd = usual.open && usual.limit < 0.3 * layout.height && !usual.rows.length;
  if (!holds(caption, usual)) return { rooms: atPageEnd ? [] : second, sure: true };
  if (second.length && gap(usual) > 2.5 * size && gap(other) < 1.5 * size) {
    // The words along a plot's axis are the plot's own.
    const labels = (area: Area) =>
      usual.parts.some(
        (part) =>
          part.right - part.left >= 3 * size &&
          area.left >= part.left - 1.5 * size &&
          area.right <= part.right + 1.5 * size &&
          area.top - part.bottom < 1.5 * size &&
          part.top - area.bottom < 1.5 * size,
      );
    const between = usual.rows
      .filter((row) => !/^[(<[]/.test(row.text))
      .flatMap((row) => {
        const area = rowArea(row);
        return labels(area) ? [] : [area];
      });
    if (near(usual, between) < gap(usual) - size) return { rooms: second, sure: true };
    return { rooms: [usual, other], sure: false };
  }
  return { rooms: [usual, ...second], sure: true };
}

/** Give each caption the side its object is on, or none. Two captions with one object between them cannot both have it:
 * the one with no other side gets it. */
function chooseSides(layout: PageLayout): Map<CaptionBlock, Room> {
  const usual = (caption: CaptionBlock): Side => (caption.target.kind === 'figure' ? 'above' : 'below');
  const likely = new Map(layout.captions.map((caption) => [caption, likelyRooms(layout, caption)]));
  const open = new Map([...likely].map(([caption, { rooms }]) => [caption, rooms]));
  const chosen = new Map<CaptionBlock, Room>();
  const settle = (caption: CaptionBlock, room: Room) => {
    chosen.set(caption, room);
    open.delete(caption);
    const { rival } = room;
    const others = rival && open.get(rival);
    if (!others || leavesRoom(layout, caption, room, rival)) return;
    open.set(
      rival,
      others.filter((other) => other.rival !== caption),
    );
  };
  while (open.size) {
    const entries = [...open].filter(([, rooms]) => rooms.length);
    if (!entries.length) break;
    const forced = entries.filter(([, rooms]) => rooms.length === 1);
    const next =
      forced.find(([one, [room]]) => room.side === usual(one)) ??
      forced[0] ??
      entries
        .filter(([caption]) => likely.get(caption)?.sure)
        .sort(([one], [other]) => one.area.top - other.area.top)[0];
    if (!next) break;
    settle(next[0], next[1][0]);
  }
  return chosen;
}

/** Whether a room holds a table for one caption and a drawing beyond it for the other. */
function leavesRoom(layout: PageLayout, caption: CaptionBlock, room: Room, rival: CaptionBlock) {
  const table = caption.target.kind === 'table' ? caption : rival;
  const figure = table === caption ? rival : caption;
  if (table.target.kind !== 'table' || figure.target.kind !== 'figure') return false;
  const side = table === caption ? room.side : opposite(room.side);
  const end = tableReach(layout, table, side);
  if (end === null) return false;
  const beyond = room.parts.filter((part) => reachOf(table, side, part).near >= end - 1);
  return holds(figure, { ...room, side: opposite(side), parts: beyond });
}

/** What stands on one side of a caption within its width, the nearest first, up to the next caption. */
function outward(layout: PageLayout, caption: CaptionBlock, side: Side) {
  const { size, span } = caption;
  const next = layout.captions.flatMap((other) => {
    const { near } = reachOf(caption, side, other.area);
    return other !== caption && near >= 0 && across(other.area, span) > 0 ? [near] : [];
  });
  const most = Math.min(Infinity, ...next);
  return [
    ...layout.parts.map((area) => ({ area, row: null })),
    ...layout.rows.filter((row) => !layout.margin.has(row)).map((row) => ({ area: rowArea(row), row })),
  ]
    .map((item) => ({ ...item, ...reachOf(caption, side, item.area) }))
    .filter(
      ({ area, near, far }) =>
        near >= -0.4 * size &&
        far <= most &&
        across(area, span) >= 0.3 * Math.min(area.right - area.left, span.right - span.left),
    )
    .sort((one, other) => one.near - other.near);
}

/** How far from its caption a table ends: over its rules, frames and lines of cells as they follow one another, until
 * body text or a wide blank. A table set between rules may hold long lines of text; then the next rule as wide as the
 * first ends it. Null where no part of it is found. */
function tableReach(layout: PageLayout, caption: CaptionBlock, side: Side): number | null {
  const { size } = caption;
  const items = outward(layout, caption, side);
  const cells = new Set(celledRows(items.flatMap(({ row }) => row ?? [])));
  // A line alone under a column of cells is that column's: an example, or a long cell's further line.
  const lefts = [...cells].map((row) => row.left);
  const edge = Math.min(...lefts);
  const isCell = (row: PageRow) =>
    cells.has(row) ||
    (row.left > edge + size && lefts.filter((left) => Math.abs(left - row.left) <= 0.3 * size).length >= 3);
  let first: Area | null = null,
    end: number | null = null,
    last = 0,
    rules = 0,
    ruled = false, // the last thing seen is a rule as wide as the first
    text = false; // body text since the table's last sure part
  for (const { area, row, near, far } of items) {
    if (near - last > (end === null ? 6 : 1.8) * size) break;
    const wide = area.right - area.left >= 5 * size,
      thin = area.bottom - area.top <= 3 * size;
    if (row && layout.prose.has(row)) {
      if (!first || !rules || rules > 2) break;
      text = true;
    } else if (row) {
      if (isCell(row) && !text && (end === null ? cells.size >= 4 : near <= end + 1.6 * size))
        end = Math.max(end ?? 0, far);
      // A line beyond the closing rule or the frame round all cells: only one more such rule goes on.
      else if ((ruled && rules > 2) || (first && first.bottom - first.top >= 4 * size && near >= (end ?? 0) - 1))
        text = true;
    } else if (!first) {
      if (!wide) continue;
      first = area;
      end = Math.max(end ?? 0, far);
      if (thin) rules = 1;
    } else {
      const same = Math.abs(area.left - first.left) <= 5 && Math.abs(area.right - first.right) <= 5;
      if (text && !(same && thin)) continue;
      if (ruled && rules > 1 && !same && !thin && near - last > 0.5 * size) break; // the next object's drawing
      end = Math.max(end ?? 0, far);
      if (same && thin) rules++;
      text = false;
    }
    ruled = !row && !!first && area.bottom - area.top <= 3 * size && Math.abs(area.right - first.right) <= 5;
    last = Math.max(last, far);
  }
  return end;
}

/** The notes right under a table: lines that open with an asterisk, a raised letter, Note or 주, and what they run on to. */
function noteRows(layout: PageLayout, table: Area, size: number) {
  const notes: PageRow[] = [];
  let end = table.bottom;
  for (const row of [...layout.rows].sort((one, other) => one.base - other.base)) {
    const area = rowArea(row);
    if (area.top < end - 0.4 * size || layout.margin.has(row) || across(area, table) <= 0) continue;
    const last = notes[notes.length - 1];
    const gap = area.top - end;
    if (gap > 1.6 * size || notes.length >= 6) break;
    if (
      !NOTE.test(row.text.trim()) &&
      !LETTERED_NOTE.test(row.printed.trim()) &&
      !(last && Math.abs(last.size - row.size) <= 0.3 && gap <= Math.max(0.5, layout.pitch - 0.8) * size)
    )
      break;
    notes.push(row);
    end = area.bottom;
  }
  return notes;
}

/** The parts and rows of a figure: outward from its caption up to a line of text that stands alone at the column's left
 * edge beyond a drawing, or a wide blank. */
function figureAreas(caption: CaptionBlock, room: Room): Area[] {
  const { size, span } = caption;
  const reach = (area: Area) => reachOf(caption, room.side, area);
  const items = [
    ...room.parts.map((area) => ({ area, row: null })),
    ...room.rows.map((row) => ({ area: rowArea(row), row })),
  ].sort((one, other) => reach(one.area).near - reach(other.area).near);
  const drawn: Area[] = [],
    texts: Area[] = [];
  let end = 0;
  for (const { area, row } of items) {
    const { near, far } = reach(area);
    if (drawn.length && near - end > 8 * size) break;
    if (row) {
      const alone =
        Math.abs(row.left - span.left) <= 1.5 * size &&
        /\p{L} ?\p{L}/u.test(row.text) &&
        !PART_LABEL.test(row.text) &&
        !room.rows.some((other) => other !== row && onOneLine(row, other)) &&
        !room.parts.some((part) => contains(part, area, 2));
      if (alone && drawn.length && near - end >= 0.15 * size) break;
      texts.push(area);
    } else drawn.push(area);
    end = Math.max(end, far);
  }
  if (!drawn.length) return [];
  const around = areaAround(drawn);
  const { far } = reach(around);
  // An axis title or a legend can stand just past the drawing. Text further out is not the figure's.
  const own = texts.filter((area) => reach(area).near <= far + 1.2 * size && across(area, around) > -3 * size);
  // A label of several lines, or a listing beside the drawing, goes on past it.
  for (const area of own)
    for (const text of texts) {
      const apart = Math.max(text.top - area.bottom, area.top - text.bottom);
      const lined =
        Math.abs(text.left - area.left) <= size ||
        Math.abs(text.left + text.right - area.left - area.right) <= 2 * size;
      if (!own.includes(text) && lined && apart <= 0.6 * size) own.push(text);
    }
  return [...drawn, ...own];
}

/** The figure or table of a caption, with the caption. Pure. */
function captionedExtent(layout: PageLayout, target: PageTarget): ObjectExtent {
  const rooms = chooseSides(layout);
  const caption = layout.captions.find((other) => other.target === target);
  const unknown = { area: null, marked: caption?.lines ?? [], blank: null };
  const room = caption && rooms.get(caption);
  if (!caption || !room) return unknown;
  let areas: Area[];
  if (target.kind === 'table') {
    const end = tableReach(layout, caption, room.side);
    if (end === null) return unknown;
    areas = outward(layout, caption, room.side).flatMap(({ area, far }) => (far <= end + 1 ? [area] : []));
    if (areas.length && room.side === 'below')
      areas.push(...noteRows(layout, areaAround(areas), caption.size).map(rowArea));
  } else {
    // A table between the figure and the next caption belongs to that caption.
    const side = opposite(room.side);
    const table = room.rival?.target.kind === 'table' && rooms.get(room.rival)?.side === side ? room.rival : null;
    const end = table && tableReach(layout, table, side);
    const free = (area: Area) => {
      if (!table || end === null) return true;
      const { near, far } = reachOf(table, side, area);
      return near >= end - 1 && far > end + 0.5; // the table's last rule ends with it
    };
    areas = figureAreas(caption, {
      ...room,
      parts: room.parts.filter(free),
      rows: room.rows.filter((row) => free(rowArea(row))),
    });
  }
  if (!areas.length) return unknown;
  return { area: areaAround([...areas, caption.area]), marked: caption.lines, blank: null };
}

/** Whether a row is a line of text and not of an equation. A line with signs in it is text where it has four words, or
 * where it opens with one that no sign follows and has three: "Since f(0) = 0, we also have". */
function isWording(row: PageRow, column: Column) {
  const text = row.text.replace(FUNCTION_WORD, '');
  const words = text.match(/\p{L}{3,}|[\p{Script=Hangul}]{2,}/gu) ?? [];
  if (words.length >= 5 && !MATH.test(text)) return true;
  if (row.left - column.left > 4 * row.size) return false;
  if (!words.length) return /^(?:and|for|otherwise)[,:]?$/.test(row.text.trim());
  if (!MATH.test(text) || words.length >= 4) return true;
  const opens = /^[a-z]{2,},? [\p{L}\d]/u.test(text);
  return opens && (row.text.match(/(?<!\p{L})[a-z]{2,}(?!\p{L})/gu)?.length ?? 0) >= 3;
}

/** The lines of an equation up to the text over and under it, and its number, on its right or on its left. Equations one
 * under the other are told apart by the clear blank between them; where there is none, all of them are shown. Nothing
 * beside the number leaves the extent open. Pure. */
function equationExtent(
  rows: readonly PageRow[],
  grid: InkGrid,
  targets: readonly PageTarget[],
  target: PageTarget,
  width: number,
  height: number,
): ObjectExtent {
  const row = rows[target.row];
  const { size, base } = row;
  const columns = pageColumns(rows, width);
  const alone = row.text.trim().length === target.label.length + 2;
  const from = alone ? columnOf(columns, row.left, row.left + size) : null;
  const atLeft = !!from && numberSide(row, from) === 'left';
  const column = atLeft ? from : columnOf(columns, row.right - size, row.right);
  // The number may end a piece that starts with dot leaders or with the equation.
  const numberLeft = Math.max(row.left, row.right - 0.62 * size * (target.printed.length + 2));
  const number = { ...rowArea(row), left: numberLeft };
  const unknown = { area: null, marked: [number], blank: null };
  if (!column) return unknown;
  const margin = marginRows(rows, [], height);
  const texts = rows.filter(
    (other) =>
      other.turn === 0 &&
      across(other, column) > 0.5 * (other.right - other.left) &&
      (isWording(other, column) || (margin.has(other) && !onOneLine(other, row))),
  );
  if (texts.some((other) => onOneLine(other, row))) return unknown;
  let top = base - 16 * size,
    bottom = base + 16 * size;
  for (const text of texts) {
    const area = rowArea(text);
    if (text.base < base) top = Math.max(top, area.bottom);
    else bottom = Math.min(bottom, area.top);
  }
  const area = { left: column.left - 3, right: column.right + 3, top, bottom };
  // What is left of a descender or an accent of the text over and under it is no line.
  const bands = inkBands(grid, area).filter(
    (band) => band.bottom - band.top > 0.2 * size || (band.top > top + 0.2 * size && band.bottom < bottom - 0.2 * size),
  );
  const middle = (number.top + number.bottom) / 2;
  const own = bands.findIndex((band) => band.top <= middle && band.bottom >= middle);
  if (own < 0) return unknown;
  let first = own,
    last = own;
  while (first > 0 && bands[first].top - bands[first - 1].bottom < 1.6 * size) first--;
  while (last < bands.length - 1 && bands[last + 1].top - bands[last].bottom < 1.6 * size) last++;
  for (const other of targets) {
    const sibling = rows[other.row];
    const aside = atLeft ? sibling.left - row.left : sibling.right - row.right;
    if (other.row === target.row || other.kind !== 'equation' || Math.abs(aside) > 2 * size) continue;
    if (sibling.base < bands[first].top || sibling.base > bands[last].bottom) continue; // already apart
    const between: { index: number; gap: number; off: number }[] = [];
    const under = sibling.base > base;
    const [upper, lower] = under ? [base, sibling.base] : [sibling.base, base];
    for (let i = first; i < last; i++) {
      const gap = bands[i + 1].top - bands[i].bottom;
      if (bands[i].bottom > upper - 0.5 * size && bands[i + 1].top < lower + 0.2 * size)
        between.push({ index: i, gap, off: Math.abs(bands[i].bottom + bands[i + 1].top - upper - lower) });
    }
    between.sort((one, another) => another.gap - one.gap);
    if (!between.length || (between.length > 1 && between[0].gap < 1.3 * between[1].gap)) continue;
    // In lines set tight the widest blank can be the one over a denominator.
    if (between[0].gap < 0.5 * size && between.some((one) => one.off < between[0].off)) continue;
    if (under) last = Math.min(last, between[0].index);
    else first = Math.max(first, between[0].index + 1);
  }
  const lines = { ...area, top: bands[first].top, bottom: bands[last].bottom };
  const formula = inkWithin(grid, atLeft ? { ...lines, left: number.right + 1 } : { ...lines, right: number.left - 1 });
  if (!formula || formula.right - formula.left < 0.5 * size) return unknown;
  const [before, after] = atLeft ? [number, formula] : [formula, number];
  return {
    area: areaAround([formula, number]),
    marked: [number],
    blank: after.left - before.right > 2 * size ? { left: before.right, right: after.left } : null,
  };
}

/** The lines of all the parts of an equation that is numbered only in parts. */
function partsExtent(extents: readonly ObjectExtent[]): ObjectExtent {
  const marked = extents.flatMap((extent) => extent.marked);
  const areas = extents.flatMap((extent) => extent.area ?? []);
  const blanks = extents.flatMap((extent) => extent.blank ?? []);
  const left = Math.max(...blanks.map((blank) => blank.left)),
    right = Math.min(...blanks.map((blank) => blank.right));
  return {
    area: areas.length ? areaAround([...areas, ...marked]) : null,
    marked,
    blank: blanks.length === extents.length && left < right ? { left, right } : null,
  };
}

/** Where the object of a target stands on its page. Pure. */
function objectExtent(
  rows: readonly PageRow[],
  grid: InkGrid,
  targets: readonly PageTarget[],
  target: PageTarget,
  width: number,
  height: number,
): ObjectExtent {
  if (target.parts) {
    const parts = targets.filter((other) => !other.parts && target.parts?.includes(other.row));
    return partsExtent(parts.map((part) => equationExtent(rows, grid, targets, part, width, height)));
  }
  return target.kind === 'equation'
    ? equationExtent(rows, grid, targets, target, width, height)
    : captionedExtent(layoutOf(rows, grid, targets, width, height), target);
}

export { objectExtent, rowArea };
export type { ObjectExtent };
