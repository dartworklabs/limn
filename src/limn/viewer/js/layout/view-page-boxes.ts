// ------------------------------------------------ Which pages stand where in the window
// The pages' boxes in the PDF area, found without measuring every page of the document.
/** The index of the first page whose foot is below a line of the window, pages.length when there is none. The pages stand
 * in one column, so the search halves them: a scroll asks this every frame, and a book has over a thousand pages. */
function pageBelow(pages: HTMLCollectionOf<Element>, line: number): number {
  let from = 0,
    to = pages.length;
  while (from < to) {
    const half = (from + to) >> 1;
    if (pages[half].getBoundingClientRect().bottom > line) to = half;
    else from = half + 1;
  }
  return from;
}
/** The pages any part of which stands between two lines of the window. */
function pagesBetween(top: number, bottom: number): Element[] {
  const pages = document.getElementsByClassName('pg'),
    out: Element[] = [];
  for (let index = pageBelow(pages, top); index < pages.length; index++) {
    if (pages[index].getBoundingClientRect().top >= bottom) break;
    out.push(pages[index]);
  }
  return out;
}
export { pageBelow, pagesBetween };
