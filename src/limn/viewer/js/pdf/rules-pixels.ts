// Visual fallback for scans and image-only regions. Compare a small grid of ink
// values at three scales. Require contrast and reject competing locations.
const gridSize = 128;
interface SamplePage {
  page: number;
  pixels: Uint8Array;
}

function sampleOffsets(width: number, height: number) {
  const offsets = [];
  for (let row = 0; row < 8; row++) {
    for (let col = 0; col < 8; col++) {
      offsets.push(Math.floor(((row + 0.5) * height) / 8) * gridSize + Math.floor(((col + 0.5) * width) / 8));
    }
  }
  return offsets;
}

function locatePixels(previous: Uint8Array, drag: number[], pages: SamplePage[]): MarkPiece | null {
  const size = gridSize;
  if (previous.length !== size * size || drag.length !== 4 || !drag.every(Number.isFinite)) return null;
  const [left, top, width, height] = drag.map((value) => Math.round(size * value));
  if (width < 8 || height < 8 || left < 0 || top < 0 || left + width > size || top + height > size) return null;
  const samples = sampleOffsets(width, height).map((offset) => previous[top * size + left + offset]);
  const mean = samples.reduce((sum, value) => sum + value, 0) / samples.length;
  const contrast = samples.reduce((sum, value) => sum + Math.abs(mean - value), 0);
  if (contrast < 16 * samples.length) return null;
  const limit = contrast * 0.28;
  const hits = [];
  for (const { page, pixels } of pages) {
    if (pixels.length !== size * size) return null;
    for (const scale of [1, 0.8, 1.25]) {
      const span = Math.round(scale * width),
        depth = Math.round(scale * height);
      const offsets = sampleOffsets(span, depth);
      for (let y = 0; y <= size - depth; y++) {
        for (let x = 0; x <= size - span; x++) {
          const base = y * size + x;
          let distance = 0;
          for (let i = 0; i < samples.length && distance <= limit; i++)
            distance += Math.abs(pixels[base + offsets[i]] - samples[i]);
          if (distance <= limit) {
            // Several shifts can agree at all 64 probes. Resolve them against the
            // full patch, keeping the distance in the same units as the probes.
            let total = 0;
            for (let row = 0; row < height; row++) {
              const origin = (top + row) * size + left;
              const target = base + Math.floor(((row + 0.5) * depth) / height) * size;
              for (let col = 0; col < width; col++) {
                const offset = Math.floor(((col + 0.5) * span) / width);
                total += Math.abs(previous[origin + col] - pixels[target + offset]);
              }
            }
            hits.push({ page, x, y, span, depth, distance: (total * samples.length) / (width * height) });
          }
          if (hits.length > 128) return null;
        }
      }
    }
  }
  const best = hits.sort((one, two) => one.distance - two.distance)[0];
  if (!best || best.distance > contrast * 0.18) return null;
  if (
    hits.some(
      (hit) =>
        hit.distance <= best.distance + contrast * 0.1 &&
        (hit.page !== best.page || Math.abs(hit.x - best.x) > width / 5 || Math.abs(hit.y - best.y) > height / 5),
    )
  )
    return null;
  return { page: best.page, frac: [best.x / size, best.y / size, best.span / size, best.depth / size] };
}
export { gridSize, locatePixels };
