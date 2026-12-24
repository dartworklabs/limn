import type { Visit } from '../app/state.ts';
import { DOC } from '../app/state.ts';

let KEYED_PAGE = 0; // the page whose line the keys 1-5 act on (keyedPageFor), 0 for none

let READING_LINE_PAGE = 0; // the reading page with a line: its line floats and names its figure

// A page line's pending state is keyed by its document and page (pageLineSlot): a save held on one document's page must
// not hold, queue or end the same page number's line of another document.
/** @param [doc] - default: the document on screen */
function pageLineSlot(page: number, doc?: string | null) {
  return (doc === undefined ? DOC || '' : doc || '') + '\u0001' + page;
}
// the page lines whose verdict is being saved (pageLineSlot), with the word it saves
const SAVING_LINES: Map<string, string> = new Map();

// The verdict pin a save out on a line has made (pageLineSlot), while the list is still read again: the line's kept
// draft is that pin's already, and a reason popover opened now is for it (openPendingReason).
const SAVED_LINES: Map<string, number> = new Map();

/** Only a verdict newer than those already seen before this write can retire its key on a later list read. */
interface PageSaveKey {
  readonly visit: Visit;
  readonly login: string;
  readonly build: string;
  readonly previousId: number;
  readonly key: string;
  readonly idem: string;
}

/** Keep a write retryable until a newer verdict appears on the line, even if the write itself answered. */
const PAGE_SAVE_KEYS = new Map<number, PageSaveKey>();

// The lines whose save out was a digit key's (pageLineSlot): Enter on any control of that line then means the reason,
// one intent with the key (openReasonOnEnter). On the word the focus rests on it pressed that word: a second verdict,
// over the one being saved.
const KEY_SAVE_OUT: Set<string> = new Set();

// The page shown as reading and the one accepting verdict keys change together.
function setReadingLinePages(readingPage: number, keyedPage: number) {
  READING_LINE_PAGE = readingPage;
  KEYED_PAGE = keyedPage;
}

/** A server list can show a verdict or an empty line (0). A stored list cannot establish either (null). */
interface PagePress {
  readonly key: string;
  readonly how: string;
  readonly visit: Visit;
  readonly login: string;
  readonly build: string;
  readonly visibleId: number | null;
  readonly dropped: readonly Pin[];
}

const NEXT_PRESS = new Map<string, PagePress>();

// A line whose word was just taken back by pressing it again (pageLineSlot): that word waits until then (a double press
// takes back one).
const TAKEN_BACK_HOLD: Map<string, { key: string; until: number }> = new Map();

// A line whose word was just saved (pageLineSlot): a press on that word waits until then too. The save ends a moment
// after the first press of a double press, and its second, landing after that, would take the fresh verdict back.
const JUST_SAVED: Map<string, { key: string; until: number }> = new Map();

// A page line's last failed save, by page: said on the line that was pressed (pageLineHtml) as well as on the status
// line, until the next press on that line, another document or build, or a list that shows the verdict it was for
// (endSaveError). The document and build it was for come with it, and the status line's message about it.
const LINE_SAVE_ERROR: Map<number, { text: string; doc: string | null; build: string; notice: Notice | null }> =
  new Map();

const CANCEL_HOLD: Map<string, number> = new Map(); // line (pageLineSlot) -> until when its [판정 취소] waits

// The lines whose take-back is out: Enter and Space on them do nothing until it answers (stopOffPageKey). What the
// focus rests on is what the line shows meanwhile, the verdict before it: Enter there would open a reason for it, or
// take that one back too. An answer that does not come must not leave the line deaf: past CANCEL_ANSWER_WAIT the keys
// are back and the status line says so; the late answer is still taken (its message, its [되돌리기]), but the focus has
// moved on by then and stays. The value says whose wait it is.
const CANCEL_OUT: Map<string, number> = new Map();

// The take-backs whose [되돌리기] the line offers too, by line (pageLineSlot): the pin and its status-line message -
// the offer lasts as long as that message (its window, or its action) - and until when a press on it waits: it comes
// where [판정 취소] was pressed, or takes the pressing key's focus, and the second tap of a double press would bring back
// what the first took. 0 after a digit key's take-back: its second press is the word's (TAKEN_BACK_HOLD).
const LINE_UNDO_OFFERS: Map<string, { id: number; n: number; until: number }> = new Map();

export {
  JUST_SAVED,
  type PagePress,
  type PageSaveKey,
  CANCEL_HOLD,
  CANCEL_OUT,
  KEYED_PAGE,
  KEY_SAVE_OUT,
  LINE_SAVE_ERROR,
  LINE_UNDO_OFFERS,
  NEXT_PRESS,
  PAGE_SAVE_KEYS,
  READING_LINE_PAGE,
  SAVED_LINES,
  SAVING_LINES,
  TAKEN_BACK_HOLD,
  pageLineSlot,
  setReadingLinePages,
};
