import { BAND, DOC, MID_OVERLAY, COARSE_POINTER_QUERY, OUTLINE_MID_OPEN, SIDE_OPEN } from '../app/state.ts';
import { $$, findMaybe } from '../platform/dom.ts';
import { LAYOUT_BAND } from '../app/rules-tables.ts';
import { isRecord } from '../platform/tables.ts';

// On a phone or tablet the system back gesture closes the top layer first (docs/handbook/viewer.md §모바일 레이아웃)
// instead of leaving Limn with a draft on screen. While a sheet, the overlay panel or the outline overlay is open, one
// CloseWatcher stands for it (Chrome on Android routes back there; modal dialogs have their own); without CloseWatcher,
// one history entry does (popstate). Closing the layer any other way removes it again, so back never has a dead press,
// and document switches never add entries (they replace the hash). Mouse devices have no system back, so nothing is
// registered there.
let BACK: { kind: string; w?: CloseWatcher } | null = null,
  BACK_SKIP = false;
// What waits for the entry on its way out (afterLayerEntry).
let AFTER_ENTRY: (() => void)[] = [];
// How long the browser has to end the viewer's own step back. It takes milliseconds or never comes: a Chrome drops the
// step without a word on a page that was reloaded out of a note being written.
const STEP_BACK_MS = 1000;
let STEP_BACK_TIMER: ReturnType<typeof setTimeout> | undefined = undefined;
// Which layer covers the document for a band (overlay = MID_OVERLAY): an open bottom-sheet dialog on top (dialogOpen -
// the caller passes it only without CloseWatcher, where a modal dialog takes the back gesture itself), then the outline
// overlay (the mid bands and the tablet sheet), then a sheet (phone, tablet) or the overlay panel (mid-overlay, a short
// band up to 900px). The desktop has none. 'dialog'|'side'|'outline'|null.
function backLayer(
  band: string | null,
  overlay: boolean,
  sideOpen: boolean,
  outlineOpen: boolean,
  dialogOpen: boolean,
) {
  if (band === LAYOUT_BAND.WIDE) return null;
  if (dialogOpen) return 'dialog';
  if (band === LAYOUT_BAND.PHONE) return sideOpen ? 'side' : null;
  if (outlineOpen) return 'outline';
  return sideOpen && (band === LAYOUT_BAND.TABLET_SHEET || overlay) ? 'side' : null;
}
// The open bottom-sheet dialog the back gesture closes first, or null: the navigation sheet, [더보기], help, the Trash,
// the status line's list.
function sheetDialog() {
  return findMaybe(
    document,
    '#nav-sheet[open],#more[open],#help[open],#trash[open],#status-list[open],#access[open]',
    HTMLDialogElement,
  );
}
// Registers or removes the back layer to match the screen (called by applySide, applyOutlineState and a sheet dialog
// opening or closing; idempotent).
function syncBackLayer(closeTopLayer: () => void) {
  const want =
    COARSE_POINTER_QUERY.matches &&
    !!backLayer(BAND, MID_OVERLAY, SIDE_OPEN, OUTLINE_MID_OPEN, !window.CloseWatcher && !!sheetDialog());
  if (want && !BACK) armBack(closeTopLayer);
  else if (!want && BACK) disarmBack();
}
// Stands one CloseWatcher for the open layer, or pushes one history entry (same URL) where CloseWatcher is missing. While
// the last layer's entry is still on its way out (BACK_SKIP: a panel that takes the outline's place) a new one would go
// with it, and the next back would leave Limn, so it is pushed once that one has gone (watchBackLayer).
function armBack(closeTopLayer: () => void) {
  if (window.CloseWatcher) {
    try {
      const watcher = new window.CloseWatcher();
      BACK = { kind: 'watcher', w: watcher };
      watcher.onclose = () => {
        if (BACK && BACK.w === watcher) {
          BACK = null;
          closeTopLayer();
        }
      };
      return;
    } catch (error) {}
  }
  BACK = { kind: 'history' };
  if (!BACK_SKIP) pushLayerEntry();
}
// Whether the history entry on screen is a layer's: the one of now, or one a reload with the layer open came back to.
function onLayerEntry() {
  const state: unknown = window.history.state;
  return isRecord(state) && !!state.limnLayer;
}
// The history entry that stands for the open layer: the same URL, marked as ours. An entry a reload came back to is
// that one: another on top of it would cost a press of back that does nothing.
function pushLayerEntry() {
  if (!onLayerEntry()) window.history.pushState({ limnLayer: 1 }, '', window.location.href);
}
// Removes the layer without closing anything: destroys the watcher, or pops our entry (that popstate is skipped). A
// layer still waiting for the last one's entry to go has none of its own to pop.
function disarmBack() {
  const layer = BACK;
  BACK = null;
  if (!layer) return;
  if (layer.kind === 'watcher') {
    if (layer.w) layer.w.destroy();
    return;
  }
  popLayerEntry();
}
// Pops the layer's entry on screen, if there is one and it is not on its way out already. A step the browser does not
// end in time is given up and not asked for again: were it only late, a second one would leave Limn. The entry then
// stays, for the next layer to use.
function popLayerEntry() {
  if (BACK_SKIP || !onLayerEntry()) return;
  BACK_SKIP = true;
  STEP_BACK_TIMER = setTimeout(endStepBack, STEP_BACK_MS);
  window.history.back();
}
// The viewer's own step back has ended or is given up: a layer opened meanwhile gets its entry, and what waited runs.
function endStepBack() {
  clearTimeout(STEP_BACK_TIMER);
  BACK_SKIP = false;
  if (BACK && BACK.kind === 'history') pushLayerEntry();
  const waiting = AFTER_ENTRY;
  AFTER_ENTRY = [];
  for (const act of waiting) act();
}
/** Run an act that adds a history entry: now, or while a closed layer's entry is still on its way out, once that one has
 * gone or is given up - history.back() ends later, and would take the new entry in its place. */
function afterLayerEntry(act: () => void) {
  if (BACK_SKIP) AFTER_ENTRY.push(act);
  else act();
}
// Called once boot() has put its layers up (a kept draft opens its sheet), and while it still waits for its first
// document: with none open, the entry of a layer that was open when the page was reloaded goes, or the next back would
// do nothing. The address stays the one on screen: the entry below may name the document the layer was opened over, and
// a page that has no document yet opens the one its address names.
function dropLeftLayer() {
  if (BACK || BACK_SKIP || !onLayerEntry()) return;
  const address = window.location.href;
  popLayerEntry();
  afterLayerEntry(() => {
    if (window.location.href !== address) window.history.replaceState(window.history.state, '', address);
  });
}
// Listen after document navigation, which reads the back entry before it is consumed. A link to a pin (namesPin) followed
// while our entry stands is no step back, though it fires popstate too: the layer stays, and the address is left for the
// listener that reads the pin.
function watchBackLayer(closeTopLayer: () => void, setHash: (doc: string) => void, namesPin: () => boolean) {
  for (const dialog of $$('#nav-sheet,#more,#help,#trash,#status-list,#access'))
    new MutationObserver(() => syncBackLayer(closeTopLayer)).observe(dialog, {
      attributes: true,
      attributeFilter: ['open'],
    });
  window.addEventListener('popstate', () => {
    const ours = BACK_SKIP || (BACK && BACK.kind === 'history');
    if (!ours || (!BACK_SKIP && namesPin())) return;
    if (DOC) setHash(DOC); // the entry below may carry an older #doc= - the document on screen stays
    if (BACK_SKIP) {
      endStepBack();
      return;
    }
    BACK = null;
    // A dialog over the sheet closes first.
    const dialog = findMaybe(document, 'dialog[open]', HTMLDialogElement);
    if (dialog) {
      dialog.close();
      syncBackLayer(closeTopLayer);
      return;
    }
    closeTopLayer();
  });
}
export { BACK, BACK_SKIP, afterLayerEntry, syncBackLayer, dropLeftLayer, sheetDialog, backLayer, watchBackLayer };
