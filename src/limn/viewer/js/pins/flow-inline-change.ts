import { findAnyPin, numbersParagraphs, paragraphWords } from '../app/state.ts';
import { pinState, reviewClose, sameReviewClose, type ReviewClose } from '../app/rules-pins.ts';
import { PIN_STATE, SCOPE_MODE, SCOPE_SOURCE } from '../app/rules-tables.ts';
import { docKindOf, pdoc, withDocQuery } from '../documents/state.ts';
import { api } from '../platform/api.ts';
import { translate } from '../platform/i18n.ts';
import { html, setHtml, type Html } from '../platform/markup.ts';
import { matchRevision, referencedCommit, REVISION_RECENT } from '../revisions/flow.ts';
import { renderParagraphDiff, withoutWords } from '../revisions/view-paragraph-diff.ts';
import { CARD_CHANGES } from './state.ts';
import { inlinePairs } from './rules-inline-change.ts';
import { inlinePassages } from './view-inline-change.ts';

/** A full hash alone needs only the scoped GET; beside a PR number it can be the branch's own commit, which that GET
 * refuses while the number names the merge. Resolve any other reference within one history page, or let the server name
 * a commit that page does not hold (an older one, a merge the list leaves out), never by guessing the latest commit.
 * The dedicated comparison remains available for ambiguous references. */
async function inlineCommit(shown: ReviewClose, doc: string | null) {
  const { ref } = shown;
  const hashes = [...new Set(ref.match(/\b[0-9a-f]{7,40}\b/g))];
  const pulls = new Set(ref.match(/#\d+/g));
  if (hashes.length > 1 || pulls.size > 1 || (!hashes.length && !pulls.size)) return null;
  if (hashes[0]?.length === 40 && !pulls.size) return hashes[0];
  const result = await api('GET /api/revisions', {
    query: withDocQuery('?limit=50', doc),
    silent: true,
    wait: 5000,
  });
  const rows = result.data.revisions || [];
  const match = matchRevision(ref, rows, REVISION_RECENT);
  if (!match || match.loose || (hashes.length && match.via !== 'sha')) {
    const named = await referencedCommit(shown, doc);
    if (!match || named?.id !== match.id) return named ? named.id : null;
  }
  const candidates = match.via === 'sha' ? rows : rows.slice(0, REVISION_RECENT);
  return candidates.filter((row) => matchRevision(match.tok, [row], 1)?.loose === match.loose).length === 1
    ? match.id
    : null;
}

/** The patch of pin pinId's own edits in `commit`. A pin can own only part of the commit. Never substitute an unrelated
 * or incomplete commit for its edits: null. */
function inlinePatch(answer: RevisionDiff, commit: string, pinId: number) {
  const scope = answer.scope;
  if (
    answer.id !== commit ||
    answer.base ||
    scope?.pin !== pinId ||
    (scope.source !== SCOPE_SOURCE.CHANGES && scope.source !== SCOPE_SOURCE.INFERRED) ||
    !(scope.hunks > 0 && scope.hunks <= 8)
  )
    return null;
  const patch =
    scope.mode === SCOPE_MODE.PIN ? scope : scope.mode === SCOPE_MODE.COMMIT && scope.other === 0 ? answer : null;
  // Large comparisons keep their dedicated view. Do not show a partial edit in the small confirmation card.
  if (!patch || patch.truncated !== false || !patch.diff || patch.diff.length > 16384) return null;
  return { diff: patch.diff, hunks: scope.hunks, inferred: scope.source === SCOPE_SOURCE.INFERRED };
}
/** Pin pinId's own edits in `commit` as passages before and after, or null when they cannot be told (inlinePatch). */
function inlineEdits(answer: RevisionDiff, commit: string, pinId: number) {
  const patch = inlinePatch(answer, commit, pinId);
  return patch && inlinePairs(patch.diff, patch.hunks);
}

/** The commit of the pin's close and the server's answer about the pin's part of it; null when no commit can be named or
 * the reader has gone on. */
async function readPinDiff(pin: Pin, current: () => boolean) {
  const doc = pdoc(pin);
  const commit = await inlineCommit(reviewClose(pin), doc);
  if (!current() || !commit) return null;
  const { data } = await api('GET /api/revision-diff', {
    query: withDocQuery('?commit=' + encodeURIComponent(commit) + '&pin=' + pin.id, doc),
    silent: true,
    wait: 5000,
  });
  return current() ? { data, commit } : null;
}
// A reading jump and the inline preview use the same commit and pin-scope checks.
async function readPinEdit(pin: Pin, current: () => boolean) {
  const found = await readPinDiff(pin, current),
    edits = found && inlineEdits(found.data, found.commit, pin.id);
  return edits && { edits, inferred: found.data.scope?.source === SCOPE_SOURCE.INFERRED };
}
/** What a card shows of the pin's change; null when it cannot be told. A HWP or Word document's is drawn as the changes
 * view draws it, a paragraph at a time, or says why there are no words to compare. */
function cardChange(answer: RevisionDiff, commit: string, pin: Pin): Html | null {
  const patch = inlinePatch(answer, commit, pin.id);
  if (!numbersParagraphs(docKindOf(pdoc(pin)))) {
    const edits = patch && inlinePairs(patch.diff, patch.hunks);
    return edits && inlinePassages(edits, patch.inferred);
  }
  const why = withoutWords(answer);
  if (why) return html`<div role="status">${why}</div>`;
  return (
    patch &&
    html`${patch.inferred ? html`<small>${translate('핀 자리로 추정')}</small>` : ''}${renderParagraphDiff(patch.diff, { neighbours: false })}`
  );
}

/** Never start a comparison build or change the reading position. Replacing the loading node (e.g. switching
 * pins or closing the preview) cancels pending paints, even when a new preview reuses the same container. */
async function showInlineChange(container: HTMLElement, pin: Pin) {
  const shown = reviewClose(pin),
    doc = pdoc(pin);
  const status = document.createElement('span');
  status.setAttribute('role', 'status');
  status.textContent = translate(paragraphWords('소스 변경 내용을 읽는 중입니다.', docKindOf(doc)));
  container.replaceChildren(status);
  function current() {
    const active = findAnyPin(shown.id);
    return (
      status.isConnected &&
      active &&
      pdoc(active) === doc &&
      pinState(active) === PIN_STATE.REVIEW &&
      sameReviewClose(shown, active)
    );
  }
  let preview;
  try {
    const found = await readPinDiff(pin, () => !!current());
    preview = found && cardChange(found.data, found.commit, pin);
  } catch {
    // The document may not have accessible history. Keep the regular comparison action available.
  }
  if (!current()) {
    // Its card left the list, or the pin closed anew, while this was read: emptied, it is read again when next shown.
    if (container.contains(status)) container.replaceChildren();
    return;
  }
  setHtml(
    container,
    html`${preview || html`<div role="status">${translate('이 핀의 변경 구간을 확인할 수 없습니다.')}</div>`}
    <button type="button" data-act="change" class="review-change-detail btn-ghost btn-sm">${translate('상세 비교 열기')}</button>`,
  );
}

/** Open or close the change in pin's card. The caller draws the list again (drawPins), which seats the element. */
function toggleCardChange(id: number) {
  if (CARD_CHANGES.delete(id)) return;
  const element = document.createElement('div');
  element.className = 'card-changes';
  CARD_CHANGES.set(id, { element, close: null });
}
/** Put every open comparison in its card's slot and start reading a new one. One whose pin is no longer awaiting
 * review closes, and one read for an earlier close is read again: [확인] on the card confirms the close it shows. */
function seatCardChanges() {
  for (const [id, change] of CARD_CHANGES) {
    const pin = findAnyPin(id),
      { element } = change;
    if (!pin || pinState(pin) !== PIN_STATE.REVIEW) {
      CARD_CHANGES.delete(id);
      continue;
    }
    document.querySelector('#review-pins .change-slot[data-id="' + id + '"]')?.replaceWith(element);
    if (change.close && !sameReviewClose(change.close, pin)) element.replaceChildren();
    if (element.isConnected && !element.hasChildNodes()) {
      change.close = reviewClose(pin);
      void showInlineChange(element, pin);
    }
  }
}

export { showInlineChange, readPinEdit, toggleCardChange, seatCardChanges };
