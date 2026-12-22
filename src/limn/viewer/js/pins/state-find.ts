/** The pin list's find while it is open: its words, what they found, and the pins it keeps besides (pins/flow-find.ts). */
import type { FindHit, FindTerm } from './rules-find.ts';

const FIND: {
  /** Whether the field stands in the list's row of tools. */
  open: boolean;
  /** What was typed, as it stands in the field. */
  query: string;
  /** The words looked for: none while nothing narrows the list. */
  terms: FindTerm[];
  /** Each found pin's hits, by its id (rules-find.ts pinHits). */
  hits: Map<number, FindHit[][]>;
  /** A pin the words did not find that was gone to from outside the list - a mark on the page, a '#12' link, a
   * notification. It stands among the results until the words change, so going to it does not end the find. */
  guest: number | null;
  /** How many each tab found, as the tabs say it. */
  counts: { open: number; review: number; done: number };
} = { open: false, query: '', terms: [], hits: new Map(), guest: null, counts: { open: 0, review: 0, done: 0 } };

/** Whether the list is narrowed now: the field may be open with nothing to look for yet. */
function finding() {
  return FIND.terms.length > 0;
}

/** Changes what the find holds. */
function setFind(change: Partial<typeof FIND>) {
  Object.assign(FIND, change);
}

export { FIND, finding, setFind };
