/** How a reference's card and what it shows change size together (docs/handbook/viewer.md §PDF 참조 미리보기). Pure. */

/** A width and a height: of a picture in points, of a window or a room in px. */
interface Size {
  width: number;
  height: number;
}
/** A card's window on its picture, in px, and the picture's scale in px to a point. */
interface CardView extends Size {
  scale: number;
}
/** The scales a picture is drawn at. */
interface ScaleRange {
  least: number;
  most: number;
}

// px: a flatter window counts as this tall when it is pulled, and a narrower one as this wide. An equation's window is
// one line, which a hand's shake would make half as large again.
const STEADY = 96;
const LEAST_WINDOW = Object.freeze({ width: 120, height: 48 }); // px, where a window shows a part of its picture

function clamp(value: number, least: number, most: number) {
  return Math.min(Math.max(value, least), Math.max(least, most));
}

/** Whether a window shows only a part of its picture, across and down. A rounded pixel is none. */
function cutSides(picture: Size, view: CardView) {
  return {
    across: picture.width * view.scale > view.width + 1,
    down: picture.height * view.scale > view.height + 1,
  };
}

/** The window on a picture at a scale: all of the picture, as far as there is room. */
function viewAt(picture: Size, scale: number, room: Size): CardView {
  return {
    scale,
    width: Math.min(room.width, picture.width * scale),
    height: Math.min(room.height, picture.height * scale),
  };
}

/**
 * A card whose corner was pulled `byX` and `byY` px from where it stood at `start`. The picture grows and shrinks with
 * the window, and the window keeps to the picture's shape, so that nothing is cut and no paper is left over. Where there
 * is no more room on one side, a pull on the other still enlarges the picture, which then scrolls. A side that shows only
 * a part of the picture opens and closes at the same scale, up to the picture's end.
 */
function pulledView(
  picture: Size,
  start: CardView,
  byX: number,
  byY: number,
  room: Size,
  { least, most }: ScaleRange,
): CardView {
  const cut = cutSides(picture, start);
  const width = clamp(start.width + byX, Math.min(LEAST_WINDOW.width, start.width), room.width),
    height = clamp(start.height + byY, Math.min(LEAST_WINDOW.height, start.height), room.height);
  const across = cut.across ? 1 : 1 + (width - start.width) / Math.max(start.width, STEADY),
    down = cut.down ? 1 : 1 + (height - start.height) / Math.max(start.height, STEADY);
  // The further pull leads; pulls against each other make up for one another.
  const turn =
    across >= 1 && down >= 1
      ? Math.max(across, down)
      : across <= 1 && down <= 1
        ? Math.min(across, down)
        : across * down;
  const filled = Math.max(cut.across ? width / picture.width : 0, cut.down ? height / picture.height : 0);
  const view = viewAt(picture, clamp(Math.max(start.scale * turn, filled), least, most), room);
  if (cut.across) view.width = Math.min(view.width, width);
  if (cut.down) view.height = Math.min(view.height, height);
  return view;
}

/** A card whose picture was zoomed to `factor` times its scale at `start`. The window grows with the picture while there
 * is room; a side that already shows only a part keeps its size. */
function zoomedView(picture: Size, start: CardView, factor: number, room: Size, { least, most }: ScaleRange): CardView {
  const cut = cutSides(picture, start);
  const view = viewAt(picture, clamp(start.scale * factor, least, most), room);
  if (cut.across) view.width = Math.min(view.width, start.width);
  if (cut.down) view.height = Math.min(view.height, start.height);
  return view;
}

export { cutSides, pulledView, viewAt, zoomedView };
export type { CardView, ScaleRange, Size };
