// ------------------------------------------------ How wide each page of a document is drawn beside the others
// Pages keep the sizes they have on paper relative to each other (docs/handbook/viewer.md §PDF 영역 전용 확대), but a
// page lying on its side in a manuscript of upright pages would make every other page smaller: fit-width fits the
// widest page, so one turned A4 page took 29% off the size of the text on every other page, on a phone too. Pure.

// The width in points each page is drawn from, in page order: its paper width - except that in a manuscript (figure
// false) at least half of whose pages are upright, a page wider than it is tall is drawn no wider than the widest
// upright page. A figure document keeps every paper width: comparing the sizes in print is what it is opened for.
function drawnWidths(pages: Pick<PageImage, 'pt_w' | 'pt_h'>[], figure: boolean): number[] {
  const widths = pages.map((page) => page.pt_w),
    upright = pages.filter((page) => !(page.pt_w > page.pt_h));
  if (figure || upright.length * 2 < pages.length) return widths;
  const cap = upright.reduce((widest, page) => Math.max(widest, page.pt_w || 0), 0);
  return widths.map((width) => Math.min(width, cap)); // an upright page is never wider than the widest of them
}

export { drawnWidths };
