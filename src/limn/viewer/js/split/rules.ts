// ------------------------------------------------ Side by side: pure decisions
// The side pane (docs/handbook/viewer.md §나란히 보기): a second document beside the main pane, read only, scrolled and
// zoomed on its own. These decide where it stands, which document it opens with, which page its top shows and how wide
// it is; nothing here reads the page.

// The least width (CSS px) of the document area - what the outline and the pin panel leave - for the two panes to stand
// side by side, each at least half of it; under it the side pane goes under the main pane.
const SPLIT_ROW_MIN = 720;
// The side pane's share of the document area (its width side by side, its height one under the other): half at first,
// the grip moves it within these bounds, and a step of the grip's keys moves it by `step`.
const SPLIT_SHARE = Object.freeze({ min: 0.25, max: 0.75, start: 0.5, step: 0.05 });

// Whether the two panes stand side by side in a document area areaWidth px wide; else one under the other. Pure.
function standsSideBySide(areaWidth: number) {
  return areaWidth >= SPLIT_ROW_MIN;
}
// The document the side pane opens with, of the instance's documents (keys, in their order) while main is on the main
// pane: main's linked translation partner (partner) while it is a document and not the main one, else the one the pane
// showed last (remembered) on the same terms, else the document after main, round to the first; null for fewer than two
// documents. Pure.
function firstSideDoc(keys: string[], main: string | null, remembered: string | null, partner: string | null = null) {
  if (keys.length < 2) return null;
  if (partner && partner !== main && keys.includes(partner)) return partner;
  if (remembered && remembered !== main && keys.includes(remembered)) return remembered;
  const at = main === null ? -1 : keys.indexOf(main);
  return keys[(at + 1) % keys.length];
}
// The reading spot at the top of a pane scrolled to scrollTop, over page boxes whose tops and heights (px, in the
// pane's content) are tops and heights: the first page whose bottom is past the top by more than a pixel, and how far
// into it (0 to 1) the top is - the same spot the main pane keeps (layout/flow.ts topAnchor). Page 1 at 0 for no
// pages. Pure.
function sideTopSpot(tops: number[], heights: number[], scrollTop: number) {
  for (let i = 0; i < tops.length; i++) {
    if (tops[i] + heights[i] > scrollTop + 1)
      return { page: i + 1, frac: heights[i] > 0 ? Math.max(0, (scrollTop - tops[i]) / heights[i]) : 0 };
  }
  return { page: 1, frac: 0 };
}
// The side pane's share held within SPLIT_SHARE's bounds; the start share for a value that is not a number. Pure.
function splitShare(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.min(SPLIT_SHARE.max, Math.max(SPLIT_SHARE.min, value))
    : SPLIT_SHARE.start;
}

export { SPLIT_SHARE, standsSideBySide, firstSideDoc, sideTopSpot, splitShare };
