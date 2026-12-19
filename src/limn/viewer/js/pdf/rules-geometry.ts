// Whether box is a page box [x, y, w, h] of four finite numbers - the shape of a pin's frac and an element's frac.
function isFrac(box: unknown): box is number[] {
  return (
    Array.isArray(box) &&
    box.length === 4 &&
    box.every((coordinate) => typeof coordinate === 'number' && Number.isFinite(coordinate))
  );
}
// Whether a piece of a mark can be drawn: an entry with a page of the build (1-based) and a box on it. The entry itself
// is read as it came - a row of a server's answer this page does not share a version with can be anything, and one that
// is not an object must leave the rest of the answer drawn.
function isPiece(piece: MarkPiece) {
  return !!piece && Number.isInteger(piece.page) && piece.page >= 1 && isFrac(piece.frac);
}
export { isFrac, isPiece };
