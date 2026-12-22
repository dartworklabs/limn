/** Finding a pin in the list (docs/handbook/viewer.md §핀 찾기): the magnifier in the list's row of tools turns the row into
 * a field, and what is typed narrows the three tabs. The field stands outside the parts drawPins draws again, so a poll
 * keeps its text, its focus and a composition. */
import {
  COARSE_POINTER_QUERY,
  DONE_ALL,
  OPEN_ALL,
  OPEN_CARDS,
  REVIEW_ALL,
  THREAD_OPEN,
  findAnyPin,
  imeKey,
} from '../app/state.ts';
import { pdoc } from '../documents/state.ts';
import { QUOTE_OPEN } from '../composer/view-text.ts';
import { setSide } from '../layout/flow.ts';
import { $, findAll, findMaybe } from '../platform/dom.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { announce } from '../platform/notices.ts';
import { drawPins, focusCard, listsFromTop } from './flow-list.ts';
import { FIND, finding, setFind } from './state-find.ts';
import { ARC_OPEN } from './view-cards.ts';
import { MESSAGE_OPEN, threadOf } from './view-card-parts.ts';
import { forgetFolds, readFind } from './view-find.ts';
import { revealListRow } from './view-walk.ts';

const field = $('#find-q');
// How long the typing has to rest before the counts are read out: each key would cut the last reading short.
const SAY_AFTER = 700;
let sayTimer: ReturnType<typeof setTimeout> | undefined;
/** Reads out what the find holds once the typing rests, for a screen reader: the tabs' numbers change in silence. */
function sayFound() {
  clearTimeout(sayTimer);
  if (!finding()) return;
  sayTimer = setTimeout(() => {
    const { open, review, done } = FIND.counts;
    if (!finding()) return;
    announce(
      open + review + done
        ? translateTemplate('찾은 핀: 열린 핀 {open} · 검토 대기 {review} · 완료 {done}', { open, review, done })
        : translateTemplate('‘{query}’ 없음', { query: FIND.query.trim() }),
    );
  }, SAY_AFTER);
}

/** Narrows the list to what the field says, every tab from its top: the first results are what is read next. */
function lookFor(query: string) {
  const narrowed = finding();
  setFind({ query, guest: null });
  readFind(OPEN_ALL.concat(REVIEW_ALL, DONE_ALL));
  if (!narrowed && !finding()) return; // spaces or a letter still being composed: the whole list stands as it is
  drawPins();
  listsFromTop();
  sayFound();
}
/** Opens the field and puts the caret in it, the words of an open find selected. A panel that is closed, or lent to a note
 * being written, shows the list for it (layout/flow.ts setSide). False while there is no pin to look for. */
function openFind(): boolean {
  if (!FIND.open && $('#find-open').hidden) return false;
  setSide(true);
  if (!FIND.open) {
    setFind({ open: true });
    drawPins();
  }
  field.focus({ preventScroll: true });
  field.select();
  return true;
}
/** Ends the find: the row of tools and the whole list come back, a card in view kept where it stands.
 * @param refocus give the focus to the magnifier: the field or its button had it */
function closeFind(refocus: boolean) {
  setFind({ open: false, query: '', guest: null });
  field.value = '';
  drawPins();
  forgetFolds();
  if (refocus) $('#find-open').focus({ preventScroll: true });
}
/** Empties the field for other words, from the note that nothing was found. */
function clearFind() {
  field.value = '';
  lookFor('');
  field.focus({ preventScroll: true });
}
/** Opens the text a card's found line comes from, where the card holds it, and brings it into the list's view. */
function showFound(id: number, place: string | undefined) {
  const pin = findAnyPin(id);
  if (!pin || !place) return;
  const held = !!document.activeElement?.closest('.find-in'),
    said = place.startsWith('t:') && String(threadOf(pin)[Number(place.slice(2))]?.text || '').trim(),
    explains = place === 'reply' || (!!said && said === String(pin.close_reply || '').trim());
  const row = () => findMaybe(document, '#list :is(.pin,.arc-row,.rv-row)[data-id="' + id + '"]', HTMLElement);
  if (row()?.matches('.arc-row')) ARC_OPEN.add((place === 'note' ? 'o:' : explains ? 'r:' : 't:') + id);
  else if (row()?.matches('.rv-row')) MESSAGE_OPEN.add('rv:' + id);
  else OPEN_CARDS.add(id);
  if (place === 'quote') QUOTE_OPEN.add(pdoc(pin) + ':' + id);
  if (place.startsWith('t:')) {
    THREAD_OPEN.add(id);
    MESSAGE_OPEN.add(id + ':' + place.slice(2));
  }
  drawPins();
  const drawn = row();
  if (drawn) revealListRow(drawn);
  if (held) focusCard(id); // the line that was pressed is gone
}

field.addEventListener('input', () => lookFor(field.value));
field.addEventListener('keydown', (event: KeyboardEvent) => {
  if (imeKey(event)) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closeFind(true);
  } else if (event.key === 'Enter') {
    event.preventDefault();
    event.stopPropagation();
    // On touch the key puts the keyboard away; with a real one the focus goes on to the first result.
    if (COARSE_POINTER_QUERY.matches) field.blur();
    else {
      // the tabs out of view keep their cards drawn
      const first = findAll(document, '#list [data-id]:is(.pin,.arc-row,.rv-row)', HTMLElement).find(
        (row) => row.getClientRects().length,
      );
      if (first) focusCard(Number(first.dataset.id));
    }
  }
});
field.addEventListener('focus', () => document.body.classList.add('find-typing'));
// What leaves the field is mostly a press on a result. The phone's sheet stands higher while the field is typed in, and an
// empty field folds away: either would move the result from under that press, so both wait until it has made its click.
let pressing = false;
document.addEventListener('pointerdown', () => (pressing = true), true);
for (const end of ['pointerup', 'pointercancel'] as const)
  document.addEventListener(
    end,
    () => {
      pressing = false;
      setTimeout(leaveField, 0);
    },
    true,
  );
/** Takes the field's leave once no press is under way: the sheet at its own height, an empty field folded away. */
function leaveField() {
  if (pressing || document.activeElement === field) return;
  document.body.classList.remove('find-typing');
  if (FIND.open && !field.value.trim() && !$('#list-find').contains(document.activeElement)) closeFind(false);
}
// Leaving the window does not leave the field, and Tab goes from an empty field to the button that closes it.
$('#list-find').addEventListener('focusout', () => setTimeout(leaveField, 0));
/** The '/' key, outside a text field: the find of the list, as ⌘F is the page's. */
document.addEventListener('keydown', (event) => {
  const target = event.target instanceof HTMLElement ? event.target : null;
  if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey || imeKey(event)) return;
  if (target?.matches('input,textarea,select,[contenteditable]') || document.querySelector('dialog[open]')) return;
  if (openFind()) event.preventDefault();
});

export { openFind, closeFind, clearFind, showFound };
