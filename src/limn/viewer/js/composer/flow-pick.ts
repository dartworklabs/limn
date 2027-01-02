// ------------------------------------------------ composer
import {
  LAYOUT,
  MID_OVERLAY,
  PICKSEQ,
  PINS,
  REPICK,
  setPickseq,
  setSnipOpen,
  COMPOSE,
  setComposeBox,
  setComposeCurrent,
  setComposeDismissedOverlap,
  setComposeIntent,
  setComposePicking,
  setRepickCandidate,
} from '../app/state.ts';
import { prepareDrag } from '../pdf/view-quote.ts';
import type { DragChoice } from '../pdf/view-quote.ts';
import { setBusy, renderComposer } from './flow-selection.ts';
import { recoverSelectionTranslation } from './flow-translation.ts';
import { html } from '../platform/markup.ts';
import { errText } from '../platform/i18n.ts';
import { API_OUT, API_WAIT, api, isApiError, isRefusal } from '../platform/api.ts';
import { endTopic } from '../platform/notices.ts';
import { LAST_POINTER } from '../platform/tooltip.ts';
import { applySide, relayout, showComposerPanel, releaseComposerPanel } from '../layout/flow.ts';
import { clearSelectionParts, revealBox, releasedDrag } from '../pdf/input-selection.ts';
import { clearPendingSave } from './view-save.ts';
import { savePin } from './flow-save.ts';
import {
  SELECTION_POPOVER_FIELD,
  drawSelectionPopover,
  isSelectionPopoverOpen,
  wantsSelectionPopover,
} from './view-selection-popover.ts';
import { refreshDoc } from '../documents/flow-rebuild.ts';
import { NOTICE_TOPIC } from '../platform/tables.ts';
import { $ } from '../platform/dom.ts';
import { LAYOUT_MODE } from '../app/rules-tables.ts';
import { overlapsFor } from '../app/rules-pins.ts';
import { isMarkdownDoc, isRegion } from '../documents/state.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { useLevel } from '../documents/rules.ts';
import { composerPins, composerQueue, composerVerdict } from './state-seams.ts';
import type { PickDrag } from './state-seams.ts';
import { banner, bannerCompare, bannerRepick } from './flow-repick-banner.ts';

/** The box a selection is kept with when no server can read it now. The stroke over a few lines of text may be a narrow
 * strip, from a letter in the first line to one under it in the last, and the server would later read the pin's words
 * from that strip. The box around the chosen lines holds them whole. A stroke within one line, over an area or from
 * column to column stays as it was drawn. */
function keptRegion(region: PickDrag, choice: DragChoice | undefined): PickDrag {
  const pieces = (choice?.mode === 'text' && choice.text?.pieces) || [];
  if (pieces.length < 2) return region;
  const widest = pieces.reduce((most, piece) => (piece[2] > most[2] ? piece : most));
  if (pieces.some((piece) => piece[0] >= widest[0] + widest[2] || piece[0] + piece[2] <= widest[0])) return region;
  const left = Math.min(...pieces.map((piece) => piece[0])),
    top = Math.min(...pieces.map((piece) => piece[1])),
    right = Math.max(...pieces.map((piece) => piece[0] + piece[2])),
    bottom = Math.max(...pieces.map((piece) => piece[1] + piece[3]));
  // The page's size in points, which the stroke is given in beside its page fractions.
  const pageWidth = (region.x1 - region.x0) / region.frac[2],
    pageHeight = (region.y1 - region.y0) / region.frac[3];
  return {
    ...region,
    x0: left * pageWidth,
    y0: top * pageHeight,
    x1: right * pageWidth,
    y1: bottom * pageHeight,
    frac: [left, top, right - left, bottom - top],
  };
}

/** Resolve a PDF region for the composer or relocation banner. Ignore stale replies and run queued saves only
 * on success. A missing source location can still leave readable PDF text in the error panel. */
async function pick(region: PickDrag, downhill?: boolean) {
  const seq = setPickseq(PICKSEQ + 1),
    repick = REPICK;
  // The first-visit hint on how to pick has been done, and a refused save's message to pick again. A re-place leaves
  // both: the composer's selection is still the one that could not be saved.
  if (!repick) endTopic(NOTICE_TOPIC.PICK);
  // When a new selection (not a re-place) starts, the previous COMPOSE.current is cleared at once, so a [핀 저장] while
  // the pick runs never saves the stale COMPOSE.current - the old place - and instead goes through the
  // COMPOSE.pendingSave queue (docs/handbook/viewer.md §패널 정리) to save the place just chosen.
  if (repick) {
    // The place it was offering is not the one being asked about now, so it goes before the question does. While
    // '되짚는 중…' stands there is nothing to confirm, and an answer still on its way about the old place - a
    // snippet's, which would redraw this banner from it - finds it gone and is dropped (view-levels.ts stillOwns).
    setRepickCandidate(repick, null);
    banner(html`<span>되짚는 중…</span>`);
  } else {
    setComposeCurrent(null);
    setComposeIntent(COMPOSE.intent + 1);
    $('#composer').hidden = false;
    setComposePicking(true);
    setBusy(true);
    $('#c-err').hidden = true;
    $('#c-body').hidden = false;
    // a second pick over a selection: its verdict buttons go off, with the reason, until the place is found
    composerVerdict().drawRow();
    const floating = COMPOSE.box && wantsSelectionPopover();
    if (floating) applySide();
    else showComposerPanel();
    // composing in the overlay pads the PDF by the panel width (CSS): re-fit now, then reveal the box
    if (MID_OVERLAY) relayout();
    if (LAYOUT !== LAYOUT_MODE.WIDE && !floating) {
      $('#right').scrollTop = 0;
      revealBox(COMPOSE.box);
    }
  }
  let answer;
  // A new selection the server cannot be reached for is not a failure: offlinePick opens the composer on it and says
  // what happens next, so the call does not say '위치 찾기 실패' over that. A re-place and a Markdown or text
  // document have no such way on, and say it.
  // While the connection is known to be gone, or the last request to end got no answer (API_OUT - the poll has not
  // counted its two failures yet), the server is not asked at all: each drag would wait out a request that cannot be
  // answered before its composer opened. And a request that is asked waits no longer than API_WAIT.PICK.
  try {
    if (!repick && !isMarkdownDoc() && (offlineNow() || API_OUT)) throw new Error('cut off');
    answer = (
      await api('POST /api/pick', {
        body: region,
        what: '위치 찾기',
        quietUnreached: !repick && !isMarkdownDoc(),
        wait: API_WAIT.PICK,
      })
    ).data;
  } catch (error) {
    if (seq !== PICKSEQ) return;
    setBusy(false);
    if (!repick) clearPendingSave();
    // The server could not be reached (a refusal carries a status): the drag is not lost. Its box stays and the
    // composer opens on a selection with no lines, which [핀 저장] keeps in the queue until the connection is back
    // (offline/flow.ts). The pick goes on until that selection stands, and offlinePick ends it: with neither a pick
    // nor a selection the note popover closes (drawSelectionPopover), and a folded sheet leaves no other field to
    // write in. A save pressed while the server was still being asked is cancelled above, like any failed pick's; one
    // pressed from here on waits for the selection.
    if (!repick && !isApiError(error) && !isMarkdownDoc()) {
      await composerQueue().pick(keptRegion(region, releasedDrag(COMPOSE.box)?.choice));
      if (seq !== PICKSEQ) return;
      if (downhill !== undefined) void recoverSelectionTranslation(region, downhill);
      if (COMPOSE.pendingSave) {
        clearPendingSave();
        savePin();
      }
      return;
    }
    if (!repick) setComposePicking(false);
    if (repick) {
      bannerRepick();
    } else {
      clearSelectionParts('compose');
      if (COMPOSE.box) {
        COMPOSE.box.remove();
        setComposeBox(null);
      }
      if (!COMPOSE.current) {
        $('#composer').hidden = true;
        releaseComposerPanel();
      }
      drawSelectionPopover();
    }
    return;
  }
  if (seq !== PICKSEQ) return;
  if (downhill !== undefined && !repick && !isRefusal(answer)) {
    await prepareDrag(answer, downhill, false, releasedDrag(COMPOSE.box)?.choice);
    if (seq !== PICKSEQ) return;
  }
  setBusy(false);
  if (!repick) setComposePicking(false);
  if (isRefusal(answer)) {
    if (answer.pdf_build_gone) {
      try {
        await refreshDoc();
      } catch (error) {}
      if (seq !== PICKSEQ) return;
      if (repick && repick.box) {
        clearSelectionParts('repick');
        repick.box.remove();
        repick.box = null;
      } else if (!repick && COMPOSE.box) {
        clearSelectionParts('compose');
        COMPOSE.box.remove();
        setComposeBox(null);
      }
    }
    if (repick) {
      bannerRepick(errText(answer));
      return;
    }
    // A failed pick never carries out a pending save, even if the PDF text can still be translated.
    setComposeCurrent(null);
    setComposeIntent(COMPOSE.intent + 1);
    clearPendingSave();
    $('#c-err').textContent = errText(answer);
    $('#c-err').hidden = false;
    $('#c-body').hidden = true;
    showComposerPanel(); // A refusal closes the popover, so its message needs the composer.
    drawSelectionPopover();
    if (
      downhill !== undefined &&
      !answer.pdf_build_gone &&
      !isMarkdownDoc() &&
      ['no_source_here', 'generated_file', 'synctex_outside', 'source_unreadable'].includes(answer.reason)
    )
      void recoverSelectionTranslation(region, downhill);
    return;
  }
  if (repick) {
    repick.cand = answer;
    bannerCompare();
    return;
  }
  const selection: ComposerSelection = answer;
  setComposeCurrent(selection);
  setComposeIntent(COMPOSE.intent + 1);
  selection.scope = null;
  selection.elSel = answer.el || null;
  if (!isRegion(answer)) {
    useLevel(selection, answer.default_level);
    if (!selection.scope) {
      selection.lo = answer.lo;
      selection.hi = answer.hi;
    }
  }
  // a freshly chosen selection - re-notified even if [별도 핀으로 저장] was pressed for a previous selection
  setComposeDismissedOverlap(null);
  selection.overlaps = overlapsFor(selection, PINS);
  // If a pin the server saw as overlapping isn't in this tab's PINS (someone else just saved it), the list is
  // re-fetched - loadPins recomputes overlap too.
  if ((answer.overlaps || []).some((overlap: PickOverlap) => !PINS.some((pin) => pin.id === overlap.id)))
    composerPins().load();
  setSnipOpen(false);
  $('#c-err').hidden = true;
  $('#c-body').hidden = false;
  renderComposer();
  if (downhill !== undefined) void recoverSelectionTranslation(region, downhill);
  // so a second drag's new location/ladder never hides above the scroll (the note stays as-is)
  $('#composer').scrollTop = 0;
  if (LAYOUT !== LAYOUT_MODE.WIDE) $('#right').scrollTop = 0;
  // Drag -> straight into the note field - the popover's by the box while it is open
  // (composer/view-selection-popover.ts), else the composer's. Never focused on touch - the virtual keyboard would pop
  // up immediately and cover the range ladder and page.
  if (LAST_POINTER === 'mouse')
    (isSelectionPopoverOpen() ? SELECTION_POPOVER_FIELD : $('#note')).focus({ preventScroll: true });
  // If [핀 저장] was pressed while the pick was still running, the queued save runs here (COMPOSE.current has just been
  // filled in).
  if (COMPOSE.pendingSave) {
    clearPendingSave();
    savePin();
  }
}
export { pick };
