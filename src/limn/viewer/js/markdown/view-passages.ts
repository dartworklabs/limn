/** Paint quoted Markdown without splitting DOM text nodes, links or the browser's active selection. */
import { isTextDoc } from '../documents/state.ts';

const MARKDOWN_QUOTE_LIMIT = 160;
const selected = new WeakMap<LinePick, Range>();

function rememberPassage(pick: LinePick, range: Range) {
  selected.set(pick, range.cloneRange());
}

function canHighlight() {
  return typeof Highlight === 'function' && typeof CSS !== 'undefined' && !!CSS.highlights;
}

function paintPassages(name: string, ranges: Range[], priority = 0) {
  if (!canHighlight()) return;
  if (!ranges.length) {
    CSS.highlights.delete(name);
    return;
  }
  const ink = new Highlight();
  for (const range of ranges) ink.add(range);
  ink.priority = priority;
  CSS.highlights.set(name, ink);
}

function chosenPassage() {
  if (!canHighlight()) return null;
  const range = CSS.highlights.get('limn-md-choice')?.values().next().value;
  return range instanceof Range && !range.collapsed ? range : null;
}

// Relate runs of visible non-space characters to their original UTF-16 DOM offsets.
// A soft break, a table cell boundary and collapsed source whitespace each count
// as one space. Treat a formula as its source TeX, never as individual rendered glyphs.
interface TextRun {
  node: Text | Element;
  offset: number;
  start: number;
  end: number;
}

function findPassage(leaves: HTMLElement[], quote: string): Range | null {
  // The stored quote stops at 160 characters. It may be only a prefix.
  if (quote.length >= MARKDOWN_QUOTE_LIMIT) return null;
  // Avoid building a word index for an entire file on each resize of a large raw pin.
  const scope = new Set<Element>(leaves);
  const roots = leaves.filter((leaf) => {
    const parent = leaf.parentElement?.closest('[data-line],[data-lo]');
    return !parent || !scope.has(parent);
  });
  let budget = 64 * 1024;
  for (const root of roots) {
    budget -= root.textContent?.length || 0;
    if (budget < 0) return null;
  }
  const runs: TextRun[] = [];
  let text = '',
    space = false;
  function visit(node: Node) {
    if (node instanceof Text) {
      let end = 0;
      for (const part of node.data.matchAll(/\S+/gu)) {
        if ((space || part.index > end) && text) text += ' ';
        const start = text.length;
        text += part[0];
        runs.push({ node, offset: part.index, start, end: text.length });
        end = part.index + part[0].length;
        space = false;
      }
      if (end < node.length) space = true;
    } else if (node instanceof Element) {
      if (node.matches('.md-diagram-tools,.md-diagram-error,.md-enlarge')) return;
      if (node.matches('[data-tex],.cc')) {
        if (space && text) text += ' ';
        const start = text.length;
        text += (node.getAttribute('data-tex') ?? node.textContent ?? '').replace(/\s+/gu, ' ');
        runs.push({ node, offset: 0, start, end: text.length });
        space = false;
        return;
      }
      if (node.matches('[data-diagram-source],.md-pic,.md-badges,button,[hidden],.sr-only')) {
        text += '\u0000';
        return;
      }
      if (node.matches('br,td,th')) space = true;
      for (const child of node.childNodes) visit(child);
    }
  }
  for (const leaf of roots) {
    space = true;
    visit(leaf);
  }
  const start = text.indexOf(quote);
  if (start < 0 || text.indexOf(quote, start + 1) >= 0) return null;
  const end = start + quote.length;
  const first = runs.find((run) => run.start <= start && start < run.end);
  const last = runs.find((run) => run.start < end && end <= run.end);
  if (!first || !last) return null;
  const range = document.createRange();
  if (first.node instanceof Text) range.setStart(first.node, first.offset + start - first.start);
  else if (start === first.start) range.setStartBefore(first.node);
  else return null;
  if (last.node instanceof Text) range.setEnd(last.node, last.offset + end - last.start);
  else if (end === last.end) range.setEndAfter(last.node);
  else return null;
  if (range.collapsed) return null;
  return range;
}

function quotedPassage(leaves: HTMLElement[], quote: string | undefined, pick?: LinePick) {
  if (!quote || !leaves.length || !canHighlight() || isTextDoc()) return null;
  // A live drag knows exactly which occurrence the reader chose, even when the
  // same words appear twice. After a redraw only a unique match is safe.
  const live = pick && selected.get(pick);
  if (live && !live.collapsed && live.commonAncestorContainer.isConnected && live.intersectsNode(leaves[0]))
    return live;
  return findPassage(leaves, quote);
}

export { MARKDOWN_QUOTE_LIMIT, rememberPassage, paintPassages, chosenPassage, quotedPassage };
