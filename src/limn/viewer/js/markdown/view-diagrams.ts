/** Draw visible Mermaid fences one at a time. Source lines remain the authority for picks and diffs. */
import { at } from '../platform/base.ts';
import { findAll, findMaybe, stopWatching } from '../platform/dom.ts';
import { translate } from '../platform/i18n.ts';
import { figureButton, pairFigures, enlargeButton } from './view-figures.ts';
import { diagramSvg } from './view-diagram-svg.ts';
import { refreshMovedSpot, putSpotBack } from './view-reading.ts';
import { lineMarks } from './state-seams.ts';
import { lineOfPlace } from './rules-location.ts';

const compared = new WeakMap<HTMLElement, string[]>();
const sourceViews = new WeakMap<HTMLElement, () => void>();
const fence = 'pre[data-lang="mermaid" i]';

// Save the two literal programs before the comparator inserts its word-level markup.
function pairDiagrams(before: HTMLElement, after: HTMLElement) {
  if (before.matches(fence) && after.matches(fence)) {
    const old = before.querySelector('code')?.textContent || '';
    const current = after.querySelector('code')?.textContent || '';
    compared.set(after, old === current ? [current] : [old, current]);
  }
}

type DiagramResult = { svg: string } | { error: 'invalid' | 'limit' | 'timeout' | 'unavailable' | 'unsupported' };
const SOURCE_BYTES = 16 * 1024;
// A drawing may take this long once the renderer is there, and the renderer (785 KB) this long to arrive.
const DRAW_MS = 2000,
  LOAD_MS = 30000;
function renderDiagram(code: string): Promise<DiagramResult> {
  if (code.length > SOURCE_BYTES || new TextEncoder().encode(code).length > SOURCE_BYTES)
    return Promise.resolve({ error: 'limit' });
  return new Promise((resolve) => {
    let worker: Worker;
    try {
      worker = new Worker(at('/vendor/mermaid/worker.mjs'), { type: 'module', name: 'ready' }); // told when its code is there
    } catch {
      resolve({ error: 'unavailable' });
      return;
    }
    const done = (reply: DiagramResult) => {
      clearTimeout(timer);
      worker.terminate();
      resolve(reply);
    };
    let timer = setTimeout(() => done({ error: 'unavailable' }), LOAD_MS);
    worker.onerror = (event) => {
      event.preventDefault();
      done({ error: 'unavailable' });
    };
    worker.onmessage = ({ data }: MessageEvent<{ ready?: unknown; svg?: unknown; error?: unknown }>) => {
      if (data?.ready === true) {
        clearTimeout(timer);
        timer = setTimeout(() => done({ error: 'timeout' }), DRAW_MS);
      } else if (typeof data?.svg === 'string') done({ svg: data.svg });
      else if (data?.error === 'limit' || data?.error === 'invalid') done({ error: data.error });
      else done({ error: 'unsupported' });
    };
    worker.postMessage({ code });
  });
}

// What the last programs came to, newest last: the drawing, or that there is none to draw. A document drawn again - an
// edit elsewhere in it, a return to it - has its unchanged diagrams at once, in the height they had.
const known = new Map<string, DiagramResult>();
const KNOWN_PROGRAMS = 32;
function rememberDiagram(program: string, result: DiagramResult) {
  if ('error' in result && (result.error === 'timeout' || result.error === 'unavailable')) return; // may go well next time
  known.delete(program);
  known.set(program, result);
  for (const oldest of known.keys()) {
    if (known.size <= KNOWN_PROGRAMS) break;
    known.delete(oldest);
  }
}

function diagramPanel(svg: string) {
  const graphic = diagramSvg(svg);
  if (!graphic) return null;
  const panel = document.createElement('span');
  panel.className = 'md-diagram';
  panel.append(
    graphic,
    enlargeButton(panel, () => diagramSvg(svg)),
  );
  return panel;
}

function renderFailure(pre: HTMLElement, reason: Extract<DiagramResult, { error: string }>['error'] = 'unsupported') {
  const message = document.createElement('span');
  message.className = 'md-diagram-error';
  message.textContent = translate(
    {
      limit: '다이어그램이 크기 한도를 넘어 원문을 표시합니다.',
      timeout: '그리는 시간이 길어져 원문을 표시합니다.',
      unavailable: 'Mermaid를 불러올 수 없어 원문을 표시합니다.',
      invalid: 'Mermaid 문법을 확인해 주세요.',
      unsupported: '지원하지 않는 다이어그램이라 원문을 표시합니다.',
    }[reason],
  );
  pre.prepend(message);
}

// Detach, rather than copy, the source while the figure is visible. Its original line nodes and
// comparison marks come back intact, and no hidden lines enter the reading-position search.
// isRead: the block stands in a document that is being read, whose reading place and pin marks follow the change.
function showDiagram(pre: HTMLElement, code: HTMLElement, body: HTMLElement, isRead: boolean) {
  const tools = document.createElement('span'),
    label = document.createElement('span');
  tools.className = 'md-diagram-tools';
  label.textContent = 'Mermaid';
  const diagram = figureButton(translate('그림'), () => change(true)),
    source = figureButton(translate('원문'), () => change(false));
  source.classList.add('md-source');
  const modes = document.createElement('span');
  modes.className = 'seg';
  modes.setAttribute('role', 'group');
  modes.setAttribute('aria-label', 'Mermaid');
  modes.append(diagram, source);
  tools.append(label, modes);
  const enlarge = body.querySelector(':scope > .md-diagram > .md-enlarge');
  if (enlarge instanceof HTMLButtonElement) tools.append(enlarge);
  const program = code.textContent || '';
  function change(drawn: boolean, isRead = true) {
    const here = isRead && !!pre.closest('#md');
    if (here) refreshMovedSpot();
    if (!tools.parentNode) pre.prepend(tools); // after the spot is made sure of: they make the block taller
    if (enlarge instanceof HTMLButtonElement) enlarge.hidden = !drawn;
    diagram.setAttribute('aria-pressed', String(drawn));
    source.setAttribute('aria-pressed', String(!drawn));
    if (drawn) {
      pre.dataset.diagramSource = program;
      code.replaceWith(body);
    } else {
      delete pre.dataset.diagramSource;
      body.replaceWith(code);
    }
    if (here) {
      lineMarks().draw();
      putSpotBack();
    }
  }
  sourceViews.set(pre, () => change(false));
  change(!pre.hasAttribute('data-prefer-source') && !pre.querySelector('.md-sel'), isRead);
}

// A jump to a line within a program must reveal that line even while its worker is starting.
function revealDiagramSource(root: HTMLElement, low: number, high: number) {
  for (const pre of findAll(root, fence, HTMLElement)) {
    const start = Number(pre.dataset.lo),
      end = Number(pre.dataset.hi);
    if (low > end || high < start || (low <= start && high >= end)) continue;
    pre.dataset.preferSource = 'true';
    sourceViews.get(pre)?.();
  }
}

// A document about to be shown in place of its earlier drawing (before, of source lines were) keeps the source open of
// each diagram the reader has it open for, found again by its fence's line in the new source (lines, lineOfPlace).
function keepOpenSources(before: HTMLElement, node: HTMLElement, were: readonly string[], lines: readonly string[]) {
  for (const pre of findAll(before, fence, HTMLElement)) {
    if (!sourceViews.has(pre) || pre.dataset.diagramSource !== undefined) continue;
    const line = lineOfPlace({ line: Number(pre.dataset.lo), lines: were }, lines),
      now = findMaybe(node, fence + '[data-lo="' + line + '"]', HTMLElement);
    if (now) now.dataset.preferSource = 'true';
  }
}

// The programs of a fence: its own, or both versions of it in a comparison. None when a character that hides or reorders
// text is in it: its source stays, where the character shows in its box.
function programsOf(pre: HTMLElement) {
  const code = pre.querySelector('code');
  if (!code || code.querySelector('.cc')) return [];
  return compared.get(pre) || [code.textContent || ''];
}
async function drawDiagram(pre: HTMLElement) {
  const programs = programsOf(pre),
    results: DiagramResult[] = [];
  for (const program of programs) {
    if (!pre.isConnected) return;
    const result = known.get(program) ?? (await renderDiagram(program));
    rememberDiagram(program, result);
    results.push(result);
    if ('error' in result) break;
  }
  if (pre.isConnected) placeDiagram(pre, results, true);
}
// How much drawing (characters of SVG) is put in a document while it goes on the page, in one task: some twenty diagrams
// of a usual size. The rest come as the reader nears them, as new ones do.
const PLACED_AT_ONCE = 256 * 1024;
// The drawings a fence came to before, or null: one of its programs is not known (drawDiagram asks a renderer), or it has
// none to draw.
function knownResults(pre: HTMLElement) {
  const programs = programsOf(pre),
    results: DiagramResult[] = [];
  for (const program of programs) {
    const result = known.get(program);
    if (!result) return null;
    results.push(result);
  }
  return results.length ? results : null;
}
// Draws the known fences of a document being put on the page, before anyone reads it, from the reading place (line)
// outwards until PLACED_AT_ONCE is reached: those left are still to draw.
function placeKnownDiagrams(blocks: HTMLElement[], line: number) {
  const away = (pre: HTMLElement) => Math.max(Number(pre.dataset.lo) - line, line - Number(pre.dataset.hi), 0),
    left: HTMLElement[] = [];
  let room = PLACED_AT_ONCE;
  for (const pre of blocks.slice().sort((one, other) => away(one) - away(other))) {
    const results = room > 0 ? knownResults(pre) : null;
    if (results) {
      placeDiagram(pre, results, false);
      for (const result of results) if ('svg' in result) room -= result.svg.length;
    } else left.push(pre);
  }
  return left;
}
// Puts what a fence's programs came to in the block: the drawings, or why there is none above the source.
function placeDiagram(pre: HTMLElement, results: DiagramResult[], isRead: boolean) {
  const code = pre.querySelector('code');
  if (!code) return;
  if (!results.length) return renderFailure(pre);
  const body = document.createElement('span');
  body.className = 'md-diagram-body';
  for (const result of results) {
    if ('error' in result) return renderFailure(pre, result.error);
    const panel = diagramPanel(result.svg);
    if (!panel) return renderFailure(pre);
    body.append(panel);
  }
  const [before, after] = findAll(body, '.md-diagram', HTMLElement);
  if (after) pairFigures(before, after);
  showDiagram(pre, code, body, isRead);
}

let drawing = false;
const waiting = new Set<HTMLElement>();
async function drawVisible() {
  if (drawing) return;
  drawing = true;
  try {
    for (const pre of waiting) {
      waiting.delete(pre);
      if (pre.isConnected) {
        try {
          await drawDiagram(pre);
        } catch {
          if (pre.isConnected) renderFailure(pre);
        }
      }
    }
  } finally {
    drawing = false;
  }
}

// The pane that scrolls element. An observer's margin reaches past the edge of its root alone: with the page as the root,
// the pane still cuts at its own edge whatever is outside it.
function scrollerOf(element: HTMLElement) {
  let pane = element.parentElement;
  while (pane && !/auto|scroll/.test(getComputedStyle(pane).overflowY)) pane = pane.parentElement;
  return pane;
}

// Each surface owns at most one set of off-screen fences. Disconnect the old observer
// even when the next document has no diagrams.
const observers = new Map<string, IntersectionObserver>();
// line: the source line the reader will stand at, 0 for the top.
function prepareDiagrams(root: HTMLElement, line = 0) {
  const surface = root.closest('#split') ? 'split' : root.closest('#revision-rendered') ? 'compare' : 'main';
  const before = observers.get(surface);
  if (before) stopWatching(before);
  observers.delete(surface);
  const blocks = placeKnownDiagrams(findAll(root, fence, HTMLElement), line);
  if (!blocks.length) return;
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const pre = entry.target;
        if (!(pre instanceof HTMLElement) || !entry.isIntersecting) continue;
        observer.unobserve(pre);
        waiting.add(pre);
      }
      void drawVisible();
    },
    { root: scrollerOf(root), rootMargin: '250px' },
  );
  observers.set(surface, observer);
  for (const pre of blocks) observer.observe(pre);
}
export { prepareDiagrams, keepOpenSources, revealDiagramSource, pairDiagrams };
