// Reads where a page's characters are drawn, for a drag that starts or ends inside a line.
import { drawnGlyphs, textEdges } from './rules-glyphs.ts';
import { releasePageData } from './state-vector.ts';
import type { SearchPage } from './flow.ts';

/** A glyph width unit of a font PDF.js has loaded, in em: a Type 3 font sets its own. A font without a usable answer
 * gets the usual thousandth, and textEdges rejects its glyphs if that is wrong. */
function glyphUnit(page: PdfPage, font: string) {
  const loaded = page.commonObjs.has(font) ? page.commonObjs.get(font) : null;
  const matrix = typeof loaded === 'object' && loaded !== null && 'fontMatrix' in loaded ? loaded.fontMatrix : null;
  const unit: unknown = Array.isArray(matrix) ? matrix[0] : null;
  return typeof unit === 'number' && Number.isFinite(unit) && unit > 0 ? unit : 0.001;
}

/** `text`, page `number` of `doc`, with its character edges measured, keeping `text` itself as its estimated page. Null
 * when no line could be measured. Rejects as PDF.js does when the page cannot be read. Many of the pages read are never
 * drawn - a lost quotation is looked for in the whole document - so what PDF.js kept for the read goes with it. */
async function readGlyphPage(
  library: PdfLibrary,
  doc: PdfDocument,
  number: number,
  text: SearchPage,
): Promise<SearchPage | null> {
  const page = await doc.getPage(number);
  try {
    const glyphs = drawnGlyphs(await page.getOperatorList(), library.OPS, (font) => glyphUnit(page, font));
    const edges = textEdges(text.items, glyphs);
    return edges.some(Boolean) ? { ...text, edges, estimated: text } : null;
  } finally {
    releasePageData(page);
  }
}
export { readGlyphPage };
