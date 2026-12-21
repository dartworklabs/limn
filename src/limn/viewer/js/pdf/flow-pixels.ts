import { META } from '../app/state.ts';
import { withDocQuery } from '../documents/state.ts';
import { gridSize, locatePixels } from './rules-pixels.ts';
import { figureBox } from './rules-figure-recovery.ts';

// Only read immutable page images already served by this document. Never start a
// historical build. Decode one page at a time and retain only its small ink grid.
async function pageSamples(build: string, name: string): Promise<Uint8Array | null> {
  const image = new Image();
  const timer = setTimeout(() => image.removeAttribute('src'), 1800);
  try {
    image.src = withDocQuery('/pages/' + encodeURIComponent(build) + '/' + encodeURIComponent(name));
    await image.decode();
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = gridSize;
    const context = canvas.getContext('2d');
    if (!context) return null;
    context.fillStyle = 'white';
    context.fillRect(0, 0, gridSize, gridSize);
    context.imageSmoothingQuality = 'high';
    context.drawImage(image, 0, 0, gridSize, gridSize);
    const { data } = context.getImageData(0, 0, gridSize, gridSize);
    const pixels = new Uint8Array(gridSize * gridSize);
    for (let i = 0; i < pixels.length; i++) pixels[i] = (data[i * 4] * 3 + data[i * 4 + 1] * 6 + data[i * 4 + 2]) / 10;
    return pixels;
  } finally {
    clearTimeout(timer);
    image.removeAttribute('src');
  }
}

async function readVisualRegion(pin: Pin, current: () => boolean) {
  const build = META?.pages_build,
    pages = META?.pages;
  if (
    !build ||
    !pages?.length ||
    !pin.pdf_build ||
    !/^pages-\d{14}$/.test(pin.pdf_build) ||
    pin.pdf_build === build ||
    !Number.isSafeInteger(pin.page) ||
    pin.page < 1 ||
    !figureBox(pin.frac) ||
    !current()
  )
    return null;
  const prior = await pageSamples(pin.pdf_build, 'page-' + pin.page + '.png');
  if (!prior || !current()) return null;
  const candidates = [];
  const centre = Math.min(pin.page, pages.length);
  for (let page = Math.max(1, centre - 2); page <= Math.min(centre + 2, pages.length); page++) {
    if (!current()) return null;
    const pixels = await pageSamples(build, pages[page - 1].name);
    if (!pixels) return null;
    candidates.push({ page, pixels });
  }
  return current() ? locatePixels(prior, pin.frac, candidates) : null;
}
export { readVisualRegion };
