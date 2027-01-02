/** The words of a drawn page for a person who cannot see it (docs/handbook/viewer.md §설명과 접근성): the page's paragraphs in
 * the order they are read, off screen beside the canvas, with the outline's headings among them, and the words each of the
 * PDF's links stands on. A page is read once it is drawn and the viewer rests. */
import { restOn } from './flow-printed-references.ts';
import {
  SEARCH_BREAK,
  readTextPage,
  searchLetters,
  searchPages,
  searchPieceBox,
  searchStretches,
  type SearchPage,
} from './flow.ts';
import { VECTOR_PDF, releasePageData } from './state-vector.ts';
import { findAll } from '../platform/dom.ts';

/** A heading of the outline, as far as a page's text needs it. */
interface PageHeading {
  title: string;
  page: number;
  depth: number;
}
let headings: readonly PageHeading[] = [];

/** A read page as paragraphs, in reading order. Lines that a paragraph was broken into are joined again, a word broken by
 * a hyphen too; the cells of one table row are one paragraph; the dots that lead to a contents page's numbers and the
 * numbers a review copy counts its lines with are left out. Pure. */
function pageParagraphs(page: SearchPage): string[] {
  const paragraphs: string[] = [];
  let above: SearchPage['lines'][number]['box'] = null;
  for (const index of page.flow.order) {
    const { box, margin } = page.lines[index],
      words = searchLetters(page, index)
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
 * of the characters are estimated. The parts of a formula set over each other are looked at one by one: a link may cover a
 * numerator alone. Brackets and stops at the ends are left out, as links differ in whether they take them. */
function wordsIn(page: SearchPage, areas: readonly number[][]): string[] {
  const rows = page.flow.order.flatMap((index) => {
    let whole: string | null = null; // the line's letters, read once for all of its parts
    const letters = () => (whole ??= searchLetters(page, index));
    return searchStretches(page.lines[index]).map(([from, to], _, { length }) => {
      const box = searchPieceBox(page, [index, from, to]);
      let known: number[][] | null = null;
      const middles = () =>
        (known ??= Array.from({ length: to - from }, (_, at) => {
          const [left, top, width, height] = searchPieceBox(page, [index, from + at, from + at + 1]);
          return [left + width / 2, top + height / 2];
        }));
      return { index, from, to, box, isStacked: length > 1, letters, middles };
    });
  });
  return areas.map(([left, top, width, height]) => {
    const found = rows.flatMap(
      ({ index, from, to, box: [rowLeft, rowTop, rowWidth, rowHeight], isStacked, letters, middles }) => {
        const within = (y: number) => y >= top && y <= top + height,
          isLevel = within(rowTop + rowHeight / 2);
        if ((!isLevel && !isStacked) || rowLeft > left + width || rowLeft + rowWidth < left) return [];
        const text = letters(),
          at = page.lines[index].at.slice(from, to),
          centres = middles(),
          isInside = ([x, y]: number[]) => x >= left && x <= left + width && (!isStacked || within(y)),
          inside = centres.map((centre, place) => (isInside(centre) ? (text[at[place]] ?? '') : '')).join('');
        if (inside.trim()) return [inside];
        if (!isLevel) return [];
        const off = ([x]: number[]) => Math.abs(x - left - width / 2),
          nearest = at[centres.reduce((best, centre, place) => (off(centre) < off(centres[best]) ? place : best), 0)];
        return [(/\S*$/.exec(text.slice(0, nearest))?.[0] ?? '') + (/^\S*/.exec(text.slice(nearest))?.[0] ?? '')];
      },
    );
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
