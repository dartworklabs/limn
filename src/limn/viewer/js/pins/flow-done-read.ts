// ------------------------------------------- Reading the done pins as result rows (docs/handbook/viewer.md §보관함)
// [결과로 읽기] (#done-read) in the done section's head turns its archive rows into result rows and back
// (pins/view-done-read.ts draws them).
import { LAYOUT, DONE_ALL, REPLY } from '../app/state.ts';
import { LAYOUT_MODE } from '../app/rules-tables.ts';
import { SECTION_OPEN, savePrefs, setSectionOpen } from '../platform/prefs.ts';
import { $ } from '../platform/dom.ts';
import { drawPins } from './flow-list.ts';
import { setDoneRead } from './view-done-read.ts';
import { parkReply } from './view-reply.ts';

// Starts (on) or ends reading. Starting parks a reply being written on a done pin as a draft (its [답글] brings the text
// back; a result row has no place for the box), opens a collapsed section (and keeps it open, as [골라서 확인] does) and
// brings the section to the top of the list; the focus stays on [결과로 읽기], which is not redrawn away.
function setDoneReading(on: boolean) {
  if (on && REPLY && DONE_ALL.some((pin) => pin.id === REPLY?.id)) parkReply();
  setDoneRead(on);
  if (on && LAYOUT !== LAYOUT_MODE.NARROW && !SECTION_OPEN.done) {
    setSectionOpen('done', true);
    savePrefs({ sec: SECTION_OPEN });
  }
  drawPins();
  // the section, not its head: a stuck head is where it is shown already and would not scroll
  if (on) $('#sec-done').scrollIntoView({ block: 'start' });
  const button = $('#done-read');
  if (!button.hidden && button.getClientRects().length) button.focus({ preventScroll: true });
}

export { setDoneReading };
