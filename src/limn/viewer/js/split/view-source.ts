// ------------------------------------------------ Side by side: a document drawn from its source
// A Markdown document in the side pane is parsed in a worker of the pane's own and drawn by the Markdown renderer with
// a render context of its own (markdown/flow-apart.ts): its images are its own tree's, its formulas drawn as the
// document view draws them, an in-document link a word. A text document is its lines, as the text surface draws them.
// Past a limit the lines are shown as they are, under a line that names the limit, as the document view does. The
// pane's spot is the source line at its top.
import { translate, translateTemplate } from '../platform/i18n.ts';
import { $, findAll, findMaybe } from '../platform/dom.ts';
import { MARKDOWN_LIMIT } from '../app/rules-tables.ts';
import { MARKDOWN_LIMITS } from '../markdown/state.ts';
import { buildApart, newApartParser, parseApart, stopApartParse } from '../markdown/flow-apart.ts';
import { hasMath, loadTexRenderer } from '../markdown/view-math.ts';
import {
  formatCount,
  limitText,
  markedCharactersText,
  namesViewText,
  srcLines,
  textNotice,
} from '../markdown/view-source.ts';
import { textLineSpan } from '../text/view.ts';
import { lineOfPlace } from '../markdown/rules-location.ts';
import { SPLIT } from './state.ts';

// The side pane's Markdown parser, apart from the document view's and the rendered compare's.
const SIDE_PARSER = newApartParser();
// Ends a parse of the side pane still waiting (another document, the pane closed).
function stopSideParse() {
  stopApartParse(SIDE_PARSER, null);
}
// Asks for the parser's code again while the pane shows a document's lines for want of it, with nothing to parse: whether
// it came. false too while an earlier question waits, or once a newer draw or the pane's close ended this one.
async function sideParserCame() {
  if (SIDE_PARSER.job || !findMaybe($('#split-body'), '.sp-md[data-limit="' + MARKDOWN_LIMIT.LOAD + '"]', HTMLElement))
    return false;
  return !!(await parseApart(SIDE_PARSER, ''))?.ok;
}
// Document doc's source lines (a Markdown document unless text) drawn for the pane: the root to put in it, or null when
// live() turned false on the way (a newer draw).
async function buildSideSource(doc: string, lines: string[], text: boolean, live: () => boolean) {
  if (lines.length > MARKDOWN_LIMITS.lines)
    return sideNotice(
      translateTemplate('이 문서는 원문이 {lines}줄이라 그리지 않습니다(한도 {limit}줄)', {
        lines: formatCount(lines.length),
        limit: formatCount(MARKDOWN_LIMITS.lines),
      }),
    );
  if (text) return sideLines(lines, null, live);
  if (lines.some((line) => line.includes('\0'))) return sideLines(lines, MARKDOWN_LIMIT.NUL, live);
  const parsed = await parseApart(SIDE_PARSER, lines.join('\n'));
  if (!parsed || !live()) return null;
  if (!parsed.ok) return sideLines(lines, String(parsed.limit || MARKDOWN_LIMIT.ERROR), live);
  if (hasMath(parsed.tokens)) {
    await loadTexRenderer();
    if (!live()) return null;
  }
  const root = await buildApart(parsed.tokens, lines, live, {
    className: 'md sp-md',
    linkTip: translate('옆 칸에서는 문서 안 링크를 따라가지 않습니다'),
    treeDoc: doc,
    tex: true,
  });
  if (root || !live()) return root;
  return sideLines(lines, MARKDOWN_LIMIT.ELEMENTS, live);
}
// The lines as they are (srcLines: each marked character in its box, or past the element limit by its name), under a
// line naming the limit that was hit (null: a text document, which is its lines), with the notice of the characters
// it marked.
async function sideLines(lines: string[], limit: string | null, live: () => boolean) {
  const drawn = await srcLines(textLineSpan, 'tx-src', () => !live(), lines);
  if (!drawn) return null;
  const root = document.createElement('article');
  root.className = 'md tx sp-md';
  root.setAttribute('translate', 'no');
  root.lang = '';
  root.style.setProperty('--gut', String(String(lines.length).length + 1));
  if (limit) {
    root.dataset.limit = limit;
    const head = document.createElement('div');
    head.className = 'md-limit';
    head.setAttribute('role', 'status');
    head.textContent = limitText(limit);
    head.lang = document.documentElement.lang;
    root.appendChild(head);
  }
  if (drawn.marked)
    root.appendChild(
      textNotice('marks', drawn.names ? namesViewText(drawn.marked) : markedCharactersText(drawn.marked)),
    );
  root.appendChild(drawn.body);
  return root;
}
// A line in the pane's place, said instead of a document it does not draw (too long, not read).
function sideNotice(text: string) {
  const notice = document.createElement('div');
  notice.className = 'md-note';
  notice.setAttribute('role', 'status');
  notice.textContent = text;
  return notice;
}
// The elements of the pane that carry a source line, in document order.
function sideLineElements() {
  return findAll($('#split-body'), '[data-line],[data-lo]', HTMLElement);
}
// The source line at the pane's top, the px of its element above the top and the source it is counted in; line 0 before
// any line.
function readLineSpot() {
  const body = $('#split-body'),
    top = body.getBoundingClientRect().top,
    elements = sideLineElements();
  let low = 0,
    high = elements.length - 1,
    at = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (elements[middle].getBoundingClientRect().top <= top) {
      at = middle;
      low = middle + 1;
    } else high = middle - 1;
  }
  if (at < 0 || body.scrollTop <= 0) return { line: 0, off: 0 };
  const element = elements[at];
  return {
    line: +(element.dataset.line || element.dataset.lo || 0),
    off: top - element.getBoundingClientRect().top,
    lines: SPLIT.lines,
  };
}
// Scrolls the pane so that spot's line - the same text in the source drawn now (lineOfPlace) - is at its top, as far
// into it as it was; the top of the document for line 0. A line no element starts on goes to the last element that
// starts before it.
function placeLineSpot(spot: { line: number; off: number; lines?: readonly string[] } | null) {
  const body = $('#split-body');
  if (!spot || !spot.line) {
    body.scrollTop = 0;
    return;
  }
  const line = lineOfPlace(spot, SPLIT.lines);
  let element =
    findMaybe(body, '[data-line="' + line + '"]', HTMLElement) ||
    findMaybe(body, '[data-lo="' + line + '"]', HTMLElement);
  if (!element)
    for (const candidate of sideLineElements()) {
      if (+(candidate.dataset.line || candidate.dataset.lo || 0) > line) break;
      element = candidate;
    }
  if (!element) return;
  body.scrollTop += element.getBoundingClientRect().top - body.getBoundingClientRect().top + spot.off;
}

export { buildSideSource, placeLineSpot, readLineSpot, sideNotice, sideParserCame, stopSideParse };
