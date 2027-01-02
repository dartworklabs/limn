/** Draw inline tokens and associate their rendered text with source lines. */
import type { MarkdownToken } from './flow-parse.ts';
import type { RenderContext } from './state.ts';
import { countedElement, isPlainText, drawText, tokenAttribute, isPauseDue } from './view-elements.ts';
import { drawLink } from './view-links.ts';
import { deferFormula, inlineTexRun, drawTexBox, inlineTexBody } from './view-math.ts';
import { drawImage } from './view-images.ts';

// ---------------- Rendered text -> source lines
// The source line each child of an inline token starts on (pure): the token's first line plus the line ends before the
// child - the line breaks (softbreak, hardbreak), and those a child took in without a break (ends, md-parse.mjs
// mdCountingEnds): a code span or a raw HTML tag that runs over a line end, a link's destination, title or label, an
// image's description. The children are flat - emphasis and links are open/close tokens among them - so a break inside
// one is counted too. Together they are every line end of the token's source: exact is true then, and lines[i] is child
// i's line. Where they are not as many, no line is told: the caller gives the whole token one range, lo..hi (its first
// to last line).
function inlineLines(token: {
  map?: number[] | null;
  content?: string;
  children?: { type: string; ends?: number }[] | null;
}): {
  exact: boolean;
  lo: number;
  hi: number;
  lines: number[];
} {
  const first = token.map ? token.map[0] + 1 : 0,
    ends = (String(token.content || '').match(/\n/g) || []).length;
  let passed = 0;
  const lines = (token.children || []).map((child) => {
    const at = first + passed;
    passed += child.type === 'softbreak' || child.type === 'hardbreak' ? 1 : child.ends || 0;
    return at;
  });
  return { exact: first > 0 && passed === ends, lo: first, hi: first ? first + ends : 0, lines };
}
// The parts of a child's content that stand on source lines of their own (pure): cut where its line ends were (cuts, in
// order), the character that stands for a line end - a code span's blank - kept with the line it ends. A part may be
// empty: a code span may open or close at a line's edge.
function linePieces(content: string, cuts: number[]): string[] {
  let from = 0;
  const pieces = cuts.map((cut) => {
    const piece = content.slice(from, cut + 1);
    from = Math.max(from, cut + 1);
    return piece;
  });
  return [...pieces, content.slice(from)];
}
// Gives element, which cannot be told apart by lines (a drawn formula, an image), the lines it covers: first..last.
function coverLines(element: HTMLElement, first: number, last: number) {
  element.dataset.lo = String(first);
  element.dataset.hi = String(last);
  element.dataset.kind = 'lines';
}
// An inline token's children into parent, its lines as inlineLines tells them. Exact: one span per source line
// (data-line), opened when the first child on that line is drawn; a line that starts inside emphasis or a link opens
// shallow copies of the open elements in its span, so its text is under its own line. A code span or a raw HTML tag over
// line ends is one element with a line span for each of its parts (drawCode), and stands in no line's span itself. Not
// exact: one span with the token's whole range (data-lo/data-hi, kind 'lines'), so a selection inside it takes all of
// those lines - never a wrong one, and never a suggestion's wrong base. A table cell's inline token has no map: its span
// carries nothing and the row's range stands for it.
function* drawInline(
  token: MarkdownToken,
  parent: HTMLElement,
  work: { n: number },
  context: RenderContext,
): Generator<void, void, void> {
  const lineInfo = inlineLines(token),
    children = token.children || [];
  const makeSpan = (line: number) => {
    const span = countedElement('span', context);
    span.className = 'ln';
    if (line) span.dataset.line = String(line);
    return span;
  };
  // The open elements, outermost first: the span of the line being drawn, then the emphasis and links open in it.
  let stack: HTMLElement[] = [makeSpan(lineInfo.exact ? lineInfo.lo : 0)],
    drawnLine = lineInfo.lo; // the line of that span; 0: one that stands for no line
  if (!lineInfo.exact && lineInfo.lo) {
    stack[0].dataset.lo = String(lineInfo.lo);
    stack[0].dataset.hi = String(lineInfo.hi);
    stack[0].dataset.kind = 'lines';
  }
  parent.appendChild(stack[0]);
  // Goes on in a span of its own for line (0: for no line), with the elements that are open opened again in it. The span
  // left behind goes when nothing was drawn in it.
  const goTo = (line: number) => {
    const [left] = stack,
      next = [makeSpan(line)];
    for (const open of stack.slice(1)) {
      const copy = open.cloneNode(false);
      if (!(copy instanceof HTMLElement)) continue;
      ++context.els;
      next[next.length - 1].appendChild(copy);
      next.push(copy);
    }
    parent.appendChild(next[0]);
    if (!left.textContent && !left.querySelector('img,br')) left.remove();
    stack = next;
    drawnLine = line;
  };
  // A <code> of class className with content in it, one line span for each source line the child is on when it is on more
  // than one.
  function* drawCode(child: MarkdownToken, line: number, className: string) {
    const isCut = lineInfo.exact && !!child.cuts;
    if (isCut) goTo(0);
    const element = countedElement('code', context);
    if (className) element.className = className;
    stack[stack.length - 1].appendChild(element);
    if (!isCut) {
      yield* drawText(element, child.content, work, context);
      return;
    }
    for (const [i, piece] of linePieces(child.content, child.cuts || []).entries()) {
      if (!piece) continue;
      const span = makeSpan(line + i);
      element.appendChild(span);
      yield* drawText(span, piece, work, context);
      if (isPauseDue(work)) yield;
    }
  }
  // The pieces of a drawn formula still to pass over: its head drew all of them at once (inlineTexRun), so they add
  // nothing here.
  let skip = 0;
  let deferredTails: HTMLElement[] | undefined;
  for (let i = 0; i < children.length; i++) {
    const child = children[i],
      line = lineInfo.lines[i];
    if (lineInfo.exact && line !== drawnLine && !skip && !/break$|_close$/.test(child.type)) goTo(line);
    const top = stack[stack.length - 1];
    switch (child.type) {
      case 'text':
        if (isPlainText(child.content, context)) top.appendChild(document.createTextNode(child.content));
        else yield* drawText(top, child.content, work, context);
        break;
      case 'code_inline':
        yield* drawCode(child, line, '');
        break;
      case 'softbreak':
      case 'hardbreak':
        // Inside a drawn formula the line end is already in the box's data-tex (drawInline's math_inline): writing it
        // again would put it in the quote twice.
        if (!skip)
          top.appendChild(child.type === 'hardbreak' ? countedElement('br', context) : document.createTextNode('\n'));
        break;
      case 'strong_open':
      case 'em_open':
      case 's_open': {
        const element = countedElement(
          child.type === 'strong_open' ? 'strong' : child.type === 'em_open' ? 'em' : 's',
          context,
        );
        top.appendChild(element);
        stack.push(element);
        break;
      }
      case 'link_open': {
        const element = drawLink(tokenAttribute(child, 'href'), context);
        top.appendChild(element);
        stack.push(element);
        break;
      }
      // Drawn by KaTeX in a box of its own (drawTexBox, its source TeX on data-tex for the quote), or its TeX as
      // written, delimiters included (mdMathInline), hidden characters in their boxes; one token per source line when
      // it is not drawn. A formula the worker cut at a line end is put back together (inlineTexRun) and drawn once, in
      // the line it starts in, and the pieces after it are passed over. Such a box carries the lines it covers itself
      // (data-lo..hi, kind 'lines' - the formula is the run those lines could not be told apart in), so a pin on it
      // keeps the source TeX for its quote and gets the formula's own lines for its range (ADR-0036 D3). Undrawn, every
      // piece stays in the line it was written on.
      case 'math_inline': {
        if (skip) {
          skip--;
          break;
        }
        const run = inlineTexRun(children, i),
          drawn = drawTexBox('code', 'md-math md-tex', run.src, inlineTexBody(child, run.src), false, context);
        if (drawn) {
          top.appendChild(drawn);
          if (run.last > i) {
            skip = (run.last - i) / 2;
            if (lineInfo.exact) coverLines(drawn, line, lineInfo.lines[run.last]);
          }
          break;
        }
        const element = countedElement('code', context);
        element.className = 'md-math';
        if (context.historical) {
          if (child.info === 'tail') deferredTails?.push(element);
          else deferredTails = deferFormula(element, run.src, inlineTexBody(child, run.src));
        }
        top.appendChild(element);
        yield* drawText(element, child.content, work, context);
        break;
      }
      case 'strong_close':
      case 'em_close':
      case 's_close':
      case 'link_close':
        if (stack.length > 1) stack.pop();
        break;
      case 'image': {
        const picture = yield* drawImage(child, work, context);
        if (lineInfo.exact && child.ends) coverLines(picture, line, line + child.ends);
        top.appendChild(picture);
        break;
      }
      case 'html_inline':
        yield* drawCode(child, line, 'md-html-in');
        break;
      default:
        if (child.content) yield* drawText(top, child.content, work, context);
    }
    if (isPauseDue(work)) yield;
  }
}

export { drawInline };
