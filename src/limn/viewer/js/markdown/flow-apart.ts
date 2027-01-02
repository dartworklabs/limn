// ------------------------------------------------ Markdown drawn apart from the document view
// A Markdown text parsed in a worker of its own and drawn by the Markdown surface's renderer (renderTokens) into a root
// of its own, with a render context of its own (newRenderContext: its lines, its element count, its marked characters,
// its headings) - the document view's MARKDOWN_VIEW is never touched. The changes view's rendered compare draws its two
// sides this way (revisions/view-rendered-compare.ts), and so does the side pane (split/view-source.ts). Each keeps a
// parser of its own (newApartParser), so a parse of one never ends the other's.
import { at } from '../platform/base.ts';
import { MARKDOWN_LIMITS, newRenderContext, keepRenderContext } from './state.ts';
import { advanceMarkdownSequence, jobAnswer, noteWorkerReady, parseTimer } from './flow-parse.ts';
import { OVER_ELEMENT_LIMIT, yieldToBrowser } from './view-elements.ts';
import { renderTokens } from './view-blocks.ts';
import type { MarkdownParse, MarkdownParseJob, MarkdownParseQuestion, MarkdownToken } from './flow-parse.ts';
import { findAll } from '../platform/dom.ts';
import { MARKDOWN_LIMIT } from '../app/rules-tables.ts';

// A parser apart from the document view's: its worker, made at its first parse, and the parse it waits on.
interface ApartParser {
  worker: Worker | null;
  job: MarkdownParseJob | null;
}
function newApartParser(): ApartParser {
  return { worker: null, job: null };
}
// Parses text with parser's worker, within MARKDOWN_LIMITS: the parse, or a limit it hit, or null when a newer parse or
// stopApartParse ended it. A parse still waiting is ended first.
function parseApart(parser: ApartParser, text: string): Promise<MarkdownParse | null> {
  stopApartParse(parser, null);
  const stop = (answer: { ok: false; limit: string }) => stopApartParse(parser, answer);
  return new Promise((resolve) => {
    let worker = parser.worker;
    try {
      if (!worker) {
        const started = new Worker(at('/md-parse.mjs'), { type: 'module' });
        worker = parser.worker = started;
        worker.onmessage = (message: MessageEvent<unknown>) => {
          const job = parser.job;
          if (noteWorkerReady(started, message.data, job, stop)) return;
          const answer = job && jobAnswer(job, message.data);
          if (!job || !answer) return;
          clearTimeout(job.t);
          parser.job = null;
          job.resolve(answer);
        };
        worker.onerror = (event) => {
          event.preventDefault();
          stop({ ok: false, limit: MARKDOWN_LIMIT.LOAD });
        };
      }
    } catch (error) {
      resolve({ ok: false, limit: MARKDOWN_LIMIT.LOAD });
      return;
    }
    const id = advanceMarkdownSequence();
    parser.job = {
      id,
      resolve,
      t: parseTimer(worker, stop),
    };
    const question: MarkdownParseQuestion = {
      id,
      text,
      limits: { nesting: MARKDOWN_LIMITS.nesting, blocks: MARKDOWN_LIMITS.blocks, inlines: MARKDOWN_LIMITS.inlines },
    };
    worker.postMessage(question);
  });
}
// Ends the parse parser waits on, if any, with answer (null: a newer one took its place), and lets its worker go.
function stopApartParse(parser: ApartParser, answer: { ok: false; limit: string } | null) {
  const job = parser.job;
  if (!job) return;
  parser.job = null;
  clearTimeout(job.t);
  if (parser.worker) {
    parser.worker.terminate();
    parser.worker = null;
  }
  job.resolve(answer);
}
// How a root is drawn apart: its class, the tip an in-document link gets instead of being followed (already in the
// screen's language), the document whose tree its images are read from (treeDoc; the document on screen without one),
// and whether its formulas are drawn (tex; compare defers typesetting until after the source diff).
interface ApartDraw {
  className: string;
  linkTip: string;
  treeDoc?: string;
  historical?: boolean;
  tex: boolean;
}
// tokens (of the source lines lines) drawn into a root of their own (ApartDraw), with a yield to the browser whenever
// renderTokens pauses (every MARKDOWN_LIMITS.chunk units of work, as the document view builds) and live() asked after
// each: null past MARKDOWN_LIMITS.elements, or once live() is false (a newer draw). Ids go (a heading's: the surface
// keeps them), and an in-document heading or another document is a word here, so the root never leaves for another
// place.
async function buildApart(
  tokens: MarkdownToken[],
  lines: string[],
  live: () => boolean,
  draw: ApartDraw,
): Promise<HTMLElement | null> {
  const root = document.createElement('div'),
    context = newRenderContext(lines);
  if (draw.historical) context.historical = true;
  if (draw.treeDoc) context.treeDoc = draw.treeDoc;
  if (draw.tex) context.tex = 0;
  root.className = draw.className;
  root.setAttribute('translate', 'no');
  root.lang = '';
  try {
    for (const pause of renderTokens(root, tokens, context)) {
      void pause;
      await yieldToBrowser();
      if (!live()) return null;
    }
  } catch (error) {
    if (error === OVER_ELEMENT_LIMIT) return null;
    throw error;
  }
  keepRenderContext(root, context); // an image that fails later draws its alt text on this root's count (onImageError)
  root.querySelectorAll('[id]').forEach((element) => element.removeAttribute('id'));
  findAll(root, '[data-act="md-anchor"],[data-act="md-doc"]', HTMLElement).forEach((link) => {
    delete link.dataset.act;
    link.removeAttribute('role');
    link.removeAttribute('tabindex');
    link.dataset.tip = draw.linkTip;
  });
  return root;
}

export { newApartParser, parseApart, stopApartParse, buildApart };
export type { ApartParser };
