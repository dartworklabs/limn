/** The words of a drawn page for a person who cannot see it (docs/handbook/viewer.md §설명과 접근성): the page's paragraphs in
 * the order they are read, off screen beside the canvas, with the outline's headings among them, and the words each of the
 * PDF's links stands on. A page is read once it is drawn and the viewer rests. */
import { restOn } from './flow-printed-references.ts';
import { SEARCH_BREAK, readTextPage, searchPages, searchPieceBox, type SearchPage } from './flow.ts';
import { VECTOR_PDF, releasePageData } from './state-vector.ts';
import { findAll } from '../platform/dom.ts';

/** A heading of the outline, as far as a page's text needs it. */
interface PageHeading {
  title: string;
  page: number;
  depth: number;
}
let headings: readonly PageHeading[] = [];

/** A line's own characters, as the PDF gives them. */
function lineLetters(page: SearchPage, index: number) {
  return page.lines[index].parts.map((part) => page.items[part.i].str).join('');
}

/** A read page as paragraphs, in reading order. Lines that a paragraph was broken into are joined again, a word broken by
 * a hyphen too; the cells of one table row are one paragraph; the dots that lead to a contents page's numbers and the
 * numbers a review copy counts its lines with are left out. Pure. */
function pageParagraphs(page: SearchPage): string[] {
  const paragraphs: string[] = [];
  let above: SearchPage['lines'][number]['box'] = null;
  for (const index of page.flow.order) {
    const { box, margin } = page.lines[index],
      words = lineLetters(page, index)
        .replace(/(?:\s?\.){4,}/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
    if (margin || !words) continue;
    const mark = page.flow.t.charAt(page.flow.rows[index].at - 1),
      before = paragraphs[paragraphs.length - 1],
      isSameRow = !!above && !!box && above.ang === box.ang && Math.abs(above.y - box.y) < 1;
    above = box;
    if (before === undefined || (mark === SEARCH_BREAK.HARD && !isSameRow)) paragraphs.push(words);
    else if (mark === SEARCH_BREAK.HYPH) paragraphs[paragraphs.length - 1] = before.slice(0, -1) + words;
    else paragraphs[paragraphs.length - 1] = before + (mark === SEARCH_BREAK.DASH ? '' : ' ') + words;
  }
  return paragraphs;
}

/** The level of the outline heading that a paragraph of a page is, or 0: its title alone, or after its number. The
 * document's name is level 1, so the outline's top level is 2. Pure. */
function headingLevel(paragraph: string, onPage: readonly PageHeading[]) {
  const squash = (text: string) => text.normalize('NFKC').replace(/\s+/g, '').toLowerCase(),
    text = squash(paragraph);
  const heading = onPage.find(({ title }) => {
    const name = squash(title);
    if (!name || !text.endsWith(name)) return false;
    const number = text.slice(0, text.length - name.length);
    return !number || /^(?:제|부록|appendix|chapter|section)?(?:[\d.]+|[a-z][\d.]*)[):장절]?$/.test(number);
  });
  return heading ? Math.min(6, heading.depth + 2) : 0;
}

/** Say which paragraphs of a page's text are headings. */
function markHeadings(text: HTMLElement) {
  const onPage = headings.filter(({ page }) => page === Number(text.dataset.of));
  for (const paragraph of text.children) {
    const level = onPage.length ? headingLevel(paragraph.getAttribute('data-words') || '', onPage) : 0;
    if (level) {
      paragraph.setAttribute('role', 'heading');
      paragraph.setAttribute('aria-level', String(level));
    } else {
      paragraph.removeAttribute('role');
      paragraph.removeAttribute('aria-level');
    }
  }
}

/** Take the outline of the document on screen; it may be read before or after the pages' text. */
function setPageHeadings(entries: readonly PageHeading[]) {
  headings = entries;
  findAll(document, '#doc .pg-text', HTMLElement).forEach(markHeadings);
}

/** Put a page's paragraphs beside its canvas. They stay when the canvas goes, so that a reader who goes back finds them.
 * Each is generated text (components.css .pg-text), as a badge's description is: a screen reader reads it, and the browser's
 * find and a copy do not take words that nobody sees. */
function showPageText(host: HTMLElement, page: SearchPage) {
  const text = document.createElement('div');
  text.className = 'pg-text sr-only';
  text.dataset.of = host.dataset.page;
  for (const words of pageParagraphs(page)) {
    const paragraph = document.createElement('p');
    paragraph.dataset.words = words;
    text.append(paragraph);
  }
  markHeadings(text);
  const picture = host.querySelector(':scope>img');
  if (picture) picture.after(text);
  else host.append(text);
}

/** The words of a read page that stand in each of `areas`, given in page fractions: '' where there are none. A character
 * is in an area with its middle; an area so narrow that it holds none has the word nearest to its own middle, as the places
 * of the characters are estimated. Brackets and stops at the ends are left out, as links differ in whether they take them. */
function wordsIn(page: SearchPage, areas: readonly number[][]): string[] {
  const boxes = page.lines.map((line, index) => searchPieceBox(page, [index, 0, line.t.length])),
    middles = new Map<number, number[]>();
  const middlesOf = (index: number) => {
    let known = middles.get(index);
    if (!known) {
      known = Array.from({ length: page.lines[index].t.length }, (_, at) => {
        const [left, , width] = searchPieceBox(page, [index, at, at + 1]);
        return left + width / 2;
      });
      middles.set(index, known);
    }
    return known;
  };
  return areas.map(([left, top, width, height]) => {
    const found = page.flow.order.flatMap((index) => {
      const [lineLeft, lineTop, lineWidth, lineHeight] = boxes[index],
        middle = lineTop + lineHeight / 2;
      if (middle < top || middle > top + height || lineLeft > left + width || lineLeft + lineWidth < left) return [];
      const letters = lineLetters(page, index),
        { at } = page.lines[index],
        centres = middlesOf(index),
        inside = centres.map((x, place) => (x >= left && x <= left + width ? (letters[at[place]] ?? '') : '')).join('');
      if (inside.trim()) return [inside];
      const off = (x: number) => Math.abs(x - left - width / 2),
        nearest = at[centres.reduce((best, x, place) => (off(x) < off(centres[best]) ? place : best), 0)];
      return [(/\S*$/.exec(letters.slice(0, nearest))?.[0] ?? '') + (/^\S*/.exec(letters.slice(nearest))?.[0] ?? '')];
    });
    return found
      .join(' ')
      .replace(/\s+/g, ' ')
      .replace(/^[\s,.;:()[\]]+/, '')
      .replace(/[\s,.;:()[\]]+$/, '')
      .slice(0, 80);
  });
}

/** Read a drawn page once the viewer rests, and put its words beside the canvas unless they are there. Null when the page
 * left the screen meanwhile, is too large to read or cannot be read. */
async function readPageWords(host: HTMLElement, doc: PdfDocument): Promise<SearchPage | null> {
  const number = Number(host.dataset.page),
    gone = () => doc !== VECTOR_PDF.doc || !host.isConnected || !VECTOR_PDF.near.has(number);
  if (!(await restOn(doc)) || gone()) return null;
  let page: SearchPage | null = searchPages(doc)[number - 1];
  if (!page) {
    page = await readTextPage(doc, number, true).catch(() => null);
    if (gone()) {
      await doc.getPage(number).then(releasePageData, () => {}); // the document may be closed
      return null;
    }
  }
  if (page && !host.querySelector(':scope>.pg-text')) showPageText(host, page);
  return page;
}

export { headingLevel, pageParagraphs, readPageWords, setPageHeadings, wordsIn };
