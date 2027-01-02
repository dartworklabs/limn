/** Where a page's printed references stand among the PDF's own links (docs/handbook/viewer.md §PDF 참조 미리보기). Pure.
 * A box is [left, top, width, height] in page fractions. */

/** Whether one of the PDF's own links already lies on a reference. Boxes of lines set close meet at their edges; only a
 * real overlap is one spot. */
function isTaken([left, top, width, height]: readonly number[], links: readonly (readonly number[])[]) {
  return links.some(
    ([otherLeft, otherTop, otherWidth, otherHeight]) =>
      Math.min(left + width, otherLeft + otherWidth) > Math.max(left, otherLeft) &&
      Math.min(top + height, otherTop + otherHeight) - Math.max(top, otherTop) > 0.3 * Math.min(height, otherHeight),
  );
}

/** The line a box stands on, of a page's lines in reading order: the one its middle is nearest to. */
function lineUnder([left, top, width, height]: readonly number[], lines: readonly (readonly number[])[]) {
  const x = left + width / 2,
    y = top + height / 2;
  let nearest = 0,
    least = Infinity;
  lines.forEach(([lineLeft, lineTop, lineWidth, lineHeight], index) => {
    const aside = Math.max(lineLeft - x, x - lineLeft - lineWidth, 0),
      off = Math.abs(lineTop + lineHeight / 2 - y);
    if (aside + off < least) [nearest, least] = [index, aside + off];
  });
  return nearest;
}

/** How many of `links`, in their order, come before a reference as the page is read: line by line in the lines' order,
 * so that one column ends before the next begins, and from the left on one line. */
function linksBefore(
  box: readonly number[],
  links: readonly (readonly number[])[],
  lines: readonly (readonly number[])[],
) {
  const line = lineUnder(box, lines);
  const next = links.findIndex((link) => {
    const other = lineUnder(link, lines);
    return other > line || (other === line && link[0] > box[0]);
  });
  return next < 0 ? links.length : next;
}

export { isTaken, linksBefore };
