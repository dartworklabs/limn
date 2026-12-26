// ------------------------------------------------ What a drawn page lacks: its canvas against the server's picture of it
// PDF.js leaves out what it cannot decode - a JPEG 2000, JBIG2 or fax picture, a font whose character map it does not
// have - and calls the page drawn. The server's picture of the page (poppler) has it. Both are compared as cells: the
// mean colours of a coarse grid, CELLS_ACROSS wide, four bytes a cell as a canvas gives them.
const CELLS_ACROSS = 48;
// From this brightness on a cell of the canvas is bare paper, and from this much darkness on a cell of the picture has ink.
const PAPER = 250,
  INK = 12;
// A cell this dark in the picture and bare on the canvas is a loss by itself: a figure, a logo. Poppler alone draws the
// borders of links, the deepest difference of a page that is drawn right: 46 over 408 pages of 72 real documents.
const DEEP_INK = 128;
// Fainter ink - lines of text - is a loss once this share of the inked cells is bare, and at least this many. On those
// 408 pages the borders of links came to 15%.
const LOST_SHARE = 0.25,
  LOST_CELLS = 24;

/** Whether every cell has one and the same colour: a canvas nothing was painted on, or lost what was. Pure. */
function isFlat(cells: ArrayLike<number>) {
  for (let i = 4; i < cells.length; i++) if (cells[i] !== cells[i % 4]) return false;
  return true;
}

/** Whether these are the cells of a bitmap with nothing in it, which a canvas shows black all over. No page is: poppler
 * draws on white paper, and a scan of a black sheet has no two cells quite alike. Pure. */
function isEmpty(cells: ArrayLike<number>) {
  return cells[0] + cells[1] + cells[2] === 0 && isFlat(cells);
}

/** Whether the canvas lacks what the picture of the same page shows: bare paper on the canvas where the picture is dark,
 * or over a good part of its ink. Differences of colour or of sharpness are no loss. The two grids are of one size. Pure. */
function lacksInk(drawn: ArrayLike<number>, picture: ArrayLike<number>) {
  let inked = 0,
    lost = 0;
  for (let i = 0; i < picture.length; i += 4) {
    const ink = 255 - Math.min(picture[i], picture[i + 1], picture[i + 2]);
    if (ink <= INK) continue;
    inked++;
    if (Math.min(drawn[i], drawn[i + 1], drawn[i + 2]) < PAPER) continue;
    if (ink >= DEEP_INK) return true;
    lost++;
  }
  return lost >= Math.max(LOST_CELLS, inked * LOST_SHARE);
}
export { CELLS_ACROSS, isEmpty, isFlat, lacksInk };
