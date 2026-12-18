// ------------------------------------------------ Translation pair: redraws
// What a moved pair redraws (docs/handbook/viewer.md §여러 문서 전환): the light poll calls refreshPair when a
// document's pair_rev moves - the link switched, the alignment or the lag list changed.

// Redraws what shows the pair's facts; the pins are read again by the poll itself.
function refreshPair() {
  // No view draws the pair's facts: the pins carry its places and the poll reads them again.
}

export { refreshPair };
