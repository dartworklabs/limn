/** Assign an existing document tab to a visible pane, keeping clicks and the overflow list's scrolling intact. */
import { DOC, SWITCHSEQ, imeKey } from '../app/state.ts';
import { docInfo } from '../documents/state.ts';
import { closeDocMenu } from '../documents/view-tabs.ts';
import { switchDocByTab } from '../documents/flow-pair.ts';
import { $, eventClosest } from '../platform/dom.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { endPress, hideTip } from '../platform/tooltip.ts';
import { chooseSideDoc } from './flow.ts';
import { SPLIT } from './state.ts';

/** The changes view can hide an open split. Only accept the two visible manuscript panes. */
function panesShown() {
  return SPLIT.open && $('#split').getClientRects().length > 0 && $('#left').getClientRects().length > 0;
}

/** Hit-test the painted element under capture so a panel, the divider or the outline cannot accept a drop. */
function paneUnder(event: PointerEvent) {
  return document.elementFromPoint(event.clientX, event.clientY)?.closest('#pdf-center, #split') ?? null;
}

/** Follow just this press until release or cancellation. A short press keeps its native click.
 * Capture on the persistent tab bar once dragging, since the overflow list folds away. */
function trackTab(start: PointerEvent, entry: DocEntry, fromMenu: boolean, suppressClick: () => void) {
  const lifetime = new AbortController(),
    options = { capture: true, signal: lifetime.signal },
    bar = $('#doc-links'),
    pointer = start.pointerId,
    turn = SPLIT.turn,
    visit = SWITCHSEQ;
  let preview: HTMLElement | null = null;
  const current = () => turn === SPLIT.turn && visit === SWITCHSEQ && panesShown();
  const finish = () => {
    lifetime.abort();
    preview?.remove();
    bar.classList.remove('tab-dragging');
    if (bar.hasPointerCapture(pointer)) bar.releasePointerCapture(pointer);
  };
  const cancel = () => {
    suppressClick();
    endPress();
    hideTip();
    finish();
  };
  window.addEventListener(
    'pointermove',
    (move) => {
      if (move.pointerId !== pointer) return;
      if (!current() || !(move.buttons & 1)) return cancel();
      if (!preview) {
        const across = Math.abs(move.clientX - start.clientX),
          down = Math.abs(move.clientY - start.clientY);
        if (Math.hypot(across, down) < 8) return;
        // Let the browser take a vertical swipe on the scrollable list.
        if (fromMenu && move.pointerType !== 'mouse' && across <= down) return;
        try {
          bar.setPointerCapture(pointer);
        } catch {
          // A pointer that has already left the window can no longer be captured.
          return cancel();
        }
        suppressClick();
        if (fromMenu) closeDocMenu(true);
        endPress();
        hideTip();
        bar.classList.add('tab-dragging');
        preview = document.createElement('div');
        preview.className = 'tab-drop';
        preview.translate = false;
        preview.setAttribute('aria-hidden', 'true');
      }
      const pane = paneUnder(move);
      if (pane === preview.parentElement) return;
      preview.remove();
      if (!pane) return;
      const label = document.createElement('span');
      label.textContent =
        pane === $('#split')
          ? translateTemplate('옆 칸에 열기 · {name}', { name: entry.name })
          : translateTemplate('주 칸에 열기 · {name}', { name: entry.name });
      preview.replaceChildren(label);
      pane.append(preview);
    },
    options,
  );
  window.addEventListener(
    'pointerup',
    (release) => {
      if (release.pointerId !== pointer) return;
      if (!current()) return cancel();
      const pane = preview && paneUnder(release);
      finish();
      if (pane === $('#split')) chooseSideDoc(entry.key);
      else if (pane === $('#pdf-center') && entry.key !== DOC) void switchDocByTab(entry.key);
    },
    options,
  );
  window.addEventListener(
    'pointercancel',
    (event) => {
      if (event.pointerId === pointer) cancel();
    },
    options,
  );
  bar.addEventListener(
    'lostpointercapture',
    (event) => {
      if (event.target === bar && event.pointerId === pointer) cancel();
    },
    options,
  );
  window.addEventListener(
    'keydown',
    (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopImmediatePropagation();
      cancel();
    },
    options,
  );
  window.addEventListener('pointerdown', cancel, options);
  window.addEventListener('resize', cancel, { signal: lifetime.signal });
  window.addEventListener('blur', cancel, { signal: lifetime.signal });
}

/** Bind only the top tabs and their overflow rows. Keyboard activation has no trailing pointer click. */
function listenToTabDrops() {
  for (const list of [$('#doc-links'), $('#doc-pop-list')]) {
    let suppress = false;
    const shortcut = (event: MouseEvent | KeyboardEvent) => {
      if (!event.shiftKey || event.altKey || event.ctrlKey || event.metaKey || !panesShown()) return;
      const button = eventClosest(event, 'button[data-act=doc]', HTMLButtonElement);
      if (!button?.dataset.doc) return;
      event.preventDefault();
      event.stopPropagation();
      closeDocMenu(true);
      hideTip();
      chooseSideDoc(button.dataset.doc);
    };
    list.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !imeKey(event)) shortcut(event);
    });
    list.addEventListener('click', (event) => {
      if (suppress && event.detail) {
        event.preventDefault();
        event.stopPropagation();
      } else shortcut(event);
    });
    list.addEventListener('pointerdown', (event) => {
      if (!event.isPrimary || event.button !== 0) return;
      suppress = false;
      const button = eventClosest(event, 'button[data-act=doc]', HTMLButtonElement),
        entry = docInfo(button?.dataset.doc ?? null);
      if (!entry || !panesShown()) return;
      trackTab(event, entry, list === $('#doc-pop-list'), () => {
        suppress = true;
      });
    });
  }
}

export { listenToTabDrops };
