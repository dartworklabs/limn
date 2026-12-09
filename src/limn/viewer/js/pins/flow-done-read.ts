// ------------------------------------------- Reading the done pins as result rows (docs/handbook/viewer.md §보관함)
// [결과로 읽기] (#done-read) in the done section's head turns its archive rows into result rows and back
// (pins/view-done-read.ts draws them).
import { SECTION_OPEN, savePrefs, setSectionOpen } from '../platform/prefs.ts';
import { $ } from '../platform/dom.ts';
import { drawPins } from './flow-list.ts';
import { setDoneRead } from './view-done-read.ts';

// Starts (on) or ends reading. Starting opens a collapsed section (and keeps it open, as [골라서 확인] does) and brings
// the section to the top of the list; the focus stays on [결과로 읽기], which is not redrawn away.
function setDoneReading(on: boolean) {
  setDoneRead(on);
  if (on && !SECTION_OPEN.done) {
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
