import { focusedElement, findClosest, TABBABLE, isTabStop } from '../platform/dom.ts';

const LINE_TEXT: WeakMap<HTMLElement, string> = new WeakMap(); // what fillPageLine last wrote into each line

// A word group that wraps (the 280px panel in English with a word armed) keeps every button at its own width,
// left-aligned (.wrapped): stretched to share the row, a lone last word would run across the whole second row. Measured
// after drawing and when the row's width changes; the class changes how the buttons grow, never where they wrap, so it
// never measures itself again. Returns whether the group wraps.
function fitWrappedWords(group: Element | null): boolean {
  if (!group) return false;
  const tops = new Set([...group.children].map((button) => Math.round(button.getBoundingClientRect().top)));
  return group.classList.toggle('wrapped', tops.size > 1);
}

// A focus on a control of one of these lines that its fitting just took out - the earlier link stepping out at a tight
// row's bar (.pv-early-out), or beside 'Enter 이유 쓰기' or [되돌리기] on a row that turned tight (components.css),
// after a resize, a zoom of the browser or of the pages, or a redraw - moves at once, without a scroll, to the control
// before it on its line ([판정 취소], 'Enter 이유 쓰기', the '#N' link), else to the line's first. Hidden with the
// focus on it, the link would take the focus away to nothing and the next Tab would start from the top (Chromium lets a
// hidden focus go a moment later: the move is made before that). Every way the fitting hides a control comes through
// here, and so does what a line holds back while it floats: its state's later rows (sinkLaterRows) and, on a phone,
// [판정 취소] (leanFloatingLine).
function keepFocusOnLine(lines: HTMLElement[]) {
  const active = focusedElement(),
    line = active ? findClosest(active, '#doc .pv', HTMLElement) : null;
  if (
    !active ||
    !line ||
    !lines.includes(line) ||
    (active.getClientRects().length && getComputedStyle(active).visibility !== 'hidden')
  )
    return;
  const controls = [...line.querySelectorAll(TABBABLE)].filter(isTabStop),
    before = controls.filter((x) => !!(x.compareDocumentPosition(active) & Node.DOCUMENT_POSITION_FOLLOWING));
  const to = before.length ? before[before.length - 1] : controls[0];
  if (to) to.focus({ preventScroll: true });
}

// The dots of a state in rows - a stacked line's, the panel's - that set nothing off. It wraps wherever its line ends,
// and the dot between two parts would then stand alone: at the end of a row (.pv-dot-end: not seen, its room kept, so
// nothing rises into it) or at the start of the next (.pv-dot-lead: gone, so the row starts at the line's edge;
// components.css). They are marked after every fit, and wherever a part comes or goes without one: a reason typed in the
// line draws it again at every key (refillLine), and a floating line lets some of its state go (leanFloatingLine). A line
// in one row has no such dot. Every state is read before any is written; a dot that is gone can let what follows it up a
// row, so its state is read again, once for each such dot at most.
function markLooseDots(lines: HTMLElement[]) {
  lines.forEach(showDots);
  let states = lines
    .filter((line) => line.matches('.pv.pv-stack'))
    .map((line) => line.querySelector(':scope>.pv-t'))
    .filter((state) => state !== null);
  while (states.length) {
    const marks = states.map(looseDots);
    states = states.filter((_, index) => {
      marks[index].forEach(([dot, mark]) => {
        dot.classList.toggle('pv-dot-end', mark === 'pv-dot-end');
        dot.classList.toggle('pv-dot-lead', mark === 'pv-dot-lead');
      });
      return marks[index].some(([, mark]) => mark === 'pv-dot-lead');
    });
  }
}

// Every dot of a line's state seen again, as markLooseDots found it.
function showDots(line: HTMLElement) {
  line
    .querySelectorAll(':scope>.pv-t :is(.pv-dot-end,.pv-dot-lead)')
    .forEach((dot) => dot.classList.remove('pv-dot-end', 'pv-dot-lead'));
}

// Each dot a state in rows draws now with the mark it wants (markLooseDots; '' between two parts of a row). One
// already marked gone is not among them, by its mark and not by its box: markLooseDots reads again until no dot goes, and
// must end also where the stylesheet leaves that dot in sight. A save's words and an armed word's hold their own dot at
// their start, so those two never end a row with one. Reads only.
function looseDots(state: Element): [Element, '' | 'pv-dot-end' | 'pv-dot-lead'][] {
  const parts = [...state.children]
      .flatMap((part) => (part.matches('.pv-rn,.pv-ra') ? [...part.children] : [part]))
      .filter((part) => part.getClientRects().length > 0),
    boxes = parts.map((part) => part.getBoundingClientRect());
  return parts.flatMap((part, index) => {
    const own = part.matches('.pv-sep'),
      dot = own ? part : part.querySelector(':scope>.pv-sep');
    if (!dot || dot.matches('.pv-dot-lead') || !dot.getClientRects().length) return [];
    const rect = dot.getBoundingClientRect(),
      middle = (rect.top + rect.bottom) / 2,
      onRow = (box: DOMRect | undefined) => !!box && box.top < middle && box.bottom > middle;
    return [[dot, !onRow(boxes[index - 1]) ? 'pv-dot-lead' : own && !onRow(boxes[index + 1]) ? 'pv-dot-end' : '']];
  });
}

export { LINE_TEXT, fitWrappedWords, keepFocusOnLine, markLooseDots, showDots };
