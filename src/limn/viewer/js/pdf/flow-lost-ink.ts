// ------------------------------------------------ Reading a drawn page and the server's picture of it as cells
import { CELLS_ACROSS, isEmpty, isFlat, lacksInk } from './rules-lost-ink.ts';
// The widest a picture is read at before it is brought down to cells: enough to average over its strokes.
const READ_ACROSS = CELLS_ACROSS * 32;

// The width a source is read at first: the cells' width doubled as often as the source allows.
function readWidth(width: number) {
  let across = CELLS_ACROSS;
  while (across * 2 <= Math.min(width, READ_ACROSS)) across *= 2;
  return across;
}
/** The mean colours of a page's cells. It halves the source step by step: a browser that shrinks a picture at one go may
 * look at a few of its pixels only, and miss thin strokes on one side of the comparison. */
function inkCells(source: HTMLCanvasElement | ImageBitmap, rows: number) {
  let from: HTMLCanvasElement | ImageBitmap = source;
  for (let across = readWidth(source.width); ; across /= 2) {
    const canvas = document.createElement('canvas');
    canvas.width = across;
    canvas.height = (rows * across) / CELLS_ACROSS;
    const context = canvas.getContext('2d', { alpha: false, willReadFrequently: across === CELLS_ACROSS });
    if (!context) return null;
    context.drawImage(from, 0, 0, canvas.width, canvas.height);
    if (from instanceof HTMLCanvasElement && from !== source) from.width = from.height = 0;
    if (across === CELLS_ACROSS) return context.getImageData(0, 0, canvas.width, canvas.height).data;
    from = canvas;
  }
}
// The rows of cells of a page as high and as wide as this.
function rowsOf(height: number, width: number) {
  return Math.max(1, Math.round((CELLS_ACROSS * height) / width));
}
/** Whether nothing is on a canvas: one colour all over. */
function isBare(canvas: HTMLCanvasElement) {
  const drawn = canvas.width ? inkCells(canvas, rowsOf(canvas.height, canvas.width)) : null;
  return !!drawn && isFlat(drawn);
}
// How often a picture that reads as empty is read, a frame apart each time.
const PICTURE_READS = 5;
/** The cells of the server's picture of a page, or null where it cannot be read. Of a picture that has just arrived WebKit
 * gives an empty bitmap now and then, without an error, and goes on doing so until the next frame is drawn. */
async function pictureCells(picture: HTMLImageElement, rows: number) {
  const width = readWidth(picture.naturalWidth);
  for (let read = 1; read <= PICTURE_READS; read++) {
    const bitmap = await createImageBitmap(picture, {
        resizeWidth: width,
        resizeHeight: (rows * width) / CELLS_ACROSS,
        resizeQuality: 'high',
      }),
      cells = inkCells(bitmap, rows);
    bitmap.close();
    if (!cells || !isEmpty(cells)) return cells;
    await new Promise(requestAnimationFrame);
  }
  return null;
}
/** Whether the canvas of a page that PDF.js has drawn lacks what the server's picture of the page shows (lacksInk). The
 * canvas is read before the first wait. Never rejects: a picture that cannot be read says nothing against the canvas. */
async function lacksPicture(canvas: HTMLCanvasElement, picture: HTMLImageElement) {
  try {
    const rows = rowsOf(canvas.height, canvas.width),
      drawn = inkCells(canvas, rows),
      shown = await pictureCells(picture, rows);
    return !!drawn && !!shown && lacksInk(drawn, shown);
  } catch (error) {
    return false;
  }
}
/** Whether a page's picture has arrived: not the one of an older build that stands until the new one is asked for. */
function isPictureThere(picture: HTMLImageElement) {
  return picture.complete && picture.naturalWidth > 0 && !picture.dataset.picture;
}
export { isBare, isPictureThere, lacksPicture };
