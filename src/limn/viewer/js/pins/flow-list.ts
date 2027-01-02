// ----------------------------------- Pin list: loading pins, drawing the list, marks on the PDF, jumping to a pin or card
// If the people list changes (a new person/name), the list is redrawn - the very first render can show a login instead
// of a name - and so is the composer's assignee row: a draft restored at boot is read before the list arrives, when
// none of its tags resolves yet.
import {
  META,
  BAND,
  DEFAULT_DOC,
  DOC,
  DONE_ALL,
  DROPPED,
  LAYOUT,
  MENTION_ONLY,
  OPEN_ALL,
  OPEN_CARDS,
  PEOPLE,
  PEOPLE_KNOWN,
  PINS,
  REPLY,
  REVIEW_ALL,
  setPinListCounts,
  SHOW_ALL,
  SIDE_OPEN,
  SWITCHSEQ,
  scrollMotion,
  setDone,
  setDoneAll,
  setDropped,
  setMentionOnly,
  setOpenAll,
  setPeople,
  setPeopleKnown,
  setPins,
  setReviewAll,
  setShowAll,
  COMPOSE,
  EDITOR,
  setEditorCurrent,
  findAnyPin,
  imeHeldIn,
  IME_ON_FREE,
} from '../app/state.ts';
import { imeOpen } from '../platform/composition.ts';
import { PAGE_FONTS, onFontsIn } from '../platform/fonts.ts';
import { historyLines } from './flow-history.ts';
import { sourceObject } from './flow-source-place.ts';
import { clearPassage, readPassage } from './flow-reading.ts';
import { restoreDroppedPin } from './flow-restore.ts';
import { type Html, html, lucideIcon, setHtml } from '../platform/markup.ts';
import { translateTemplate, translate } from '../platform/i18n.ts';
import {
  ORDER,
  SECTION_OPEN,
  SECTION_SEEN,
  listOrderOf,
  savePrefs,
  setOrder,
  selectSection,
  setSectionSeen,
} from '../platform/prefs.ts';
import { API_WAIT, api } from '../platform/api.ts';
import {
  drawBanners,
  drawChips,
  drawOffers,
  dropStaleReview,
  lineNote,
  noticeFocus,
  noticeSeen,
  offersIn,
} from '../platform/notices.ts';
import { drawDocTabs, multiDoc } from '../documents/view-tabs.ts';
import { setViewMode } from '../revisions/flow.ts';
import { docTitle, switchDoc, viaDoc } from '../documents/flow-switch.ts';
import { setLastPinsRevision } from '../documents/flow-polling.ts';
import { noteNewPins } from '../documents/flow-updates.ts';
import { syncPinWalk, revealListRow } from './view-walk.ts';
import { popoverFreeArea } from '../pdf/view-area.ts';
import { applySide, makePinRoom, setSide } from '../layout/flow.ts';
import { currentFigurePage, isElementLost, hasMark, pastPlace, pinPieces, pinPlace } from '../pdf/view-figure.ts';
import { estimatedSentence, recoveredQuote, recoverQuotes, reviewPending } from '../pdf/view-recovery.ts';
import { disputedRow, rowQuote, isTextSelection, pinQuotePieces } from '../pdf/view-quote.ts';
import { QUOTE_OPEN } from '../composer/view-text.ts';
import { movingPin } from '../pdf/input-selection.ts';
import { jumpToPinLines, drawPinMarks } from '../markdown/view-marks.ts';
import { recomputeOverlap, renderOverlapBanner } from '../composer/view-overlap.ts';
import { badgeName, mentionsMe } from './view-card-parts.ts';
import { doneCard, drawTrash, openTrash, listDropped } from './view-cards.ts';
import { syncMarkReview } from './view-mark-review.ts';
import { seatCardChanges } from './flow-inline-change.ts';
import { drawReviewPick } from './view-review-pick.ts';
import { FIND, finding, setFind } from './state-find.ts';
import { drawFindNone, foundCount, foundIn, paintFound, readFind } from './view-find.ts';
import { drawDoneRead } from './view-done-read.ts';
import { marksShow } from './input-hide-marks.ts';
import { renderAssignNew } from '../composer/input-mentions.ts';
import { parkReply, renderReplyOutcome, replyNote } from './view-reply.ts';
import { NOTICE_DOT, NOTICE_HOST, NOTICE_KIND } from '../platform/tables.ts';
import {
  $,
  $$,
  badgeFocus,
  badgeRefocus,
  eventElement,
  findAll,
  findMaybe,
  focusedElement,
  findClosest,
} from '../platform/dom.ts';
import { LAYOUT_MODE, PIN_STATE, VIEW_MODE } from '../app/rules-tables.ts';
import { pinState } from '../app/rules-pins.ts';
import { isMarkdownDoc, docInfo, pdoc } from '../documents/state.ts';
import { notePinChanges, noteReviewChanges } from './flow-changes.ts';
import { endJumpForScroll } from '../layout/flow-scroll.ts';
import { selectReviewStop, syncReviewRoute } from './view-review-route.ts';
import { pinVerdicts } from './state-seams.ts';
import { CONFIRMING, CONFIRMING_PIN, DELETING, PURGING } from './state.ts';
import { editDirty, renderEdit } from './view-edit.ts';
import { arrivePage } from '../pdf/view-page-jump.ts';
import { roveSegment } from '../platform/segments.ts';
import {
  drawSectionHead,
  cardRows,
  drawOrderControl,
  derivePinLists,
  listOpen,
  listDone,
  listReview,
} from './view-list-sections.ts';
import {
  LAZY_IO,
  LAZY_WIDTH,
  LAZY_HEIGHT,
  drawCards,
  drawDoneRows,
  lazyCards,
  lazyWatch,
  lazyAgain,
  listScroller,
  listKeep,
} from './view-list-scroll.ts';
import {
  markBadgeSides,
  MARK_COVERS,
  markCoverSkip,
  markReveal,
  MARK_TAB,
  markTabKey,
  markCoversMoved,
} from './view-mark-covers.ts';
import { REVISION_VIEW } from '../revisions/state.ts';
import { drawPinGuideActions } from '../revisions/view-pin-guide.ts';

/** What the cards show of the people: when one of them was last here is not on a card. */
function peopleOnCards(): string {
  return JSON.stringify(PEOPLE.map((person) => ({ ...person, last_seen: '' })));
}
/** Read who can be named and draw the cards again when that changes what they show. Before the first list there is no
 * card to draw. */
async function loadPeople() {
  try {
    const answer = (await api('GET /api/people', { what: '사람 목록', silent: true })).data;
    if (Array.isArray(answer.people)) {
      const was = peopleOnCards(),
        first = !PEOPLE_KNOWN;
      setPeople(answer.people);
      setPeopleKnown(true);
      const changed = peopleOnCards() !== was;
      if (changed && PINS_APPLIED_SEQ) drawPins();
      if (changed || first) renderAssignNew();
    }
  } catch (error) {}
}
// A refresh that started earlier must not replace one already applied from a newer request. A failed request claims no
// snapshot.
let PINS_LOAD_SEQ = 0,
  PINS_APPLIED_SEQ = 0;
// Capture membership before the review filter and optimistic actions can hide a live pin.
let SERVER_ACTIVE_PIN_IDS: ReadonlySet<number> | null = null;
// Applies an accepted snapshot: announces transitions on the status line, keeps active editors honest (an edit or reply
// whose pin left says so there too, with a dot on [핀 N]), then redraws the current document.
/**
 * Apply a fresh snapshot while retaining dirty or saving editors whose pin is still present, including a rival close.
 */
function applyPinLists(rows: Pin[], dropped: Pin[], lists: ReturnType<typeof derivePinLists>) {
  const openBefore = OPEN_ALL,
    reviewBefore = REVIEW_ALL;
  notePinChanges(openBefore, rows, dropped, gotoReview, (id) => restoreDroppedPin(id, loadPins));
  noteReviewChanges(reviewBefore, rows);
  noteNewPins(rows, dropped); // others' new pins (documents/flow-updates.ts)
  setOpenAll(lists.openAll);
  setReviewAll(lists.reviewAll);
  setDoneAll(lists.doneAll);
  setDropped(dropped);
  setPins(lists.openHere);
  setDone(lists.doneHere);
  // A pin whose [확인] waits for its undo stays in the verdict order (verdictOrder) as this snapshot has it - still
  // awaiting review - and leaves it once the snapshot does not have it so (deleted from another window, reopened,
  // confirmed elsewhere).
  CONFIRMING.forEach((id) => {
    const fresh = rows.find((row) => row.id === id);
    if (fresh && pinState(fresh) === PIN_STATE.REVIEW) CONFIRMING_PIN.set(id, fresh);
    else CONFIRMING_PIN.delete(id);
  });
  const card = EDITOR.current;
  if (card && !OPEN_ALL.some((pin) => pin.id === card.id)) {
    if (rows.some((pin) => pin.id === card.id) && (EDITOR.saving || editDirty())) selectSection('open');
    else {
      lineNote(
        translateTemplate('편집 중이던 핀 #{id} 이 목록에서 빠졌습니다(다른 쪽에서 닫았거나 지움)', { id: card.id }),
        NOTICE_KIND.WARN,
        null,
        { dot: NOTICE_DOT.SIDE },
      );
      setEditorCurrent(null);
    }
  }
  const replyBox = REPLY;
  if (replyBox && !rows.some((pin) => pin.id === replyBox.id)) {
    parkReply();
    lineNote('답글을 쓰던 핀이 목록에서 빠졌습니다(지워짐) — 쓰던 글은 남겨 둡니다', NOTICE_KIND.WARN, null, {
      dot: NOTICE_DOT.SIDE,
    });
  }
  if (!SECTION_SEEN.open) {
    // Start on an actionable list. Polls must never change the user's selection.
    if (!lists.openHere.length && lists.reviewAll.some((pin) => pdoc(pin) === DOC || !DOC)) selectSection('review');
    setSectionSeen('open', new Set(OPEN_ALL.map((pin) => pin.id)));
    setSectionSeen('review', new Set(REVIEW_ALL.map((pin) => pin.id)));
    setSectionSeen('done', new Set(DONE_ALL.map((pin) => pin.id)));
  }
  drawPins();
  marks();
  drawDocTabs();
  if (COMPOSE.current) {
    recomputeOverlap();
    renderOverlapBanner();
  } // if the list changes (someone else's save/completion), overlap is recomputed too
}
// What else looks at each snapshot once it is applied and drawn, registered by the module that needs it.
const LIST_READERS: (() => void)[] = [];
/** Run `read` after every applied snapshot, a stored one included. */
function afterPins(read: () => void) {
  LIST_READERS.push(read);
}
// Fetches one pin snapshot and its Trash. Returns whether it applied; only a newer applied snapshot supersedes it: a
// read another one started later overtook (a light poll's, an action's) returns false and draws nothing, and the list
// stays as the newer one drew it. A failed read is a banner on top of the panel with [다시 시도], which goes by itself once
// the light poll has read the list.
// The reads of the list on their way, by their sequence: a newer one that is applied ends the older ones, whose failure
// would be said of a list that is there.
const LIST_READS = new Map<number, AbortController>();
/** Read the list and the Trash and show them. Prepare both lists before advancing the sequence. A lost body leaves the
 * last applied pair intact. */
async function loadPins() {
  const seq = ++PINS_LOAD_SEQ;
  const overtaken = new AbortController();
  LIST_READS.set(seq, overtaken);
  try {
    return await readPins(seq, overtaken.signal);
  } finally {
    LIST_READS.delete(seq);
  }
}
/** One read of the list, the seq-th of this page: whether it was applied. */
async function readPins(seq: number, signal: AbortSignal) {
  // A replay needs the identity of every pin. A response with no readable body cannot establish absence.
  const identified = (pin: Pin) => Number.isSafeInteger(pin?.id);
  let rows: Pin[], dropped: Pin[];
  let lists, serverIds;
  // A transport failure on either read stops the refresh and belongs on the list banner.
  const readTrash = () =>
    api('GET /api/pins/dropped', {
      what: '핀 읽기', // one read of the list to its reader: its own words read as a deletion that failed
      where: NOTICE_HOST.LIST,
      wait: API_WAIT.FILE, // the whole list is lost with it: on a thin line it stands behind a page picture or PDF.js
      signal,
      retry: () => {
        loadPins();
      },
    });
  let trashRead: ReturnType<typeof readTrash> | undefined;
  try {
    const active = await api('GET /api/pins', {
      query: '?all=1',
      what: '핀 읽기',
      where: NOTICE_HOST.LIST,
      signal,
      retry: () => {
        loadPins();
      },
      // Not before the server has read the pins, or one deleted in between would be in neither list; and not after they
      // have come, which on a thin line is long, with the few bytes of the Trash behind whatever was asked for since.
      began: () => {
        trashRead = readTrash();
        trashRead.catch(() => {}); // awaited below, unless the pins themselves do not come
      },
    });
    rows = active.data;
    if (seq < PINS_APPLIED_SEQ || !rows?.every(identified)) return false;
    const trash = await (trashRead || readTrash());
    dropped = trash.data?.dropped;
    if (seq < PINS_APPLIED_SEQ || !dropped?.every(identified)) return false;
    serverIds = active.cached || trash.cached ? null : new Set(rows.map((pin) => pin.id));
    // A pin whose [삭제] is out is off the lists already: a snapshot from before the server heard of it does not bring it
    // back for a moment, on its card or as its page's verdict.
    const listed = rows.filter((pin) => !DELETING.has(pin.id));
    lists = derivePinLists(listed, DOC, DEFAULT_DOC, CONFIRMING);
  } catch (error) {
    // the newest read is lost: the next light poll that is answered reads the list again, though its revision stands
    if (seq === PINS_LOAD_SEQ) setLastPinsRevision(null);
    return false;
  }
  loadPeople();
  // All-document lists drive notices; only the current document's open and done pins drive its marks and rows.
  // before the redraw it makes: a page verdict line stops reading '판정 읽는 중…' with this list (pageLineHtml)
  PINS_APPLIED_SEQ = seq;
  for (const [older, read] of LIST_READS) if (older < seq) read.abort();
  SERVER_ACTIVE_PIN_IDS = serverIds;
  for (const id of DELETING.keys()) DELETING.set(id, rows.find((pin) => pin.id === id) || null);
  applyPinLists(rows, dropped, lists);
  LIST_READERS.forEach((read) => read());
  return true;
}
// Reads the list again for a caller that goes on to act on it as it stands (a pin link opening its card). Resolves true
// when the list now shows a snapshot asked for by this call or a later one - its own read applied, or a newer read that
// overtook it did - and false only when none since the call has applied (the read failed and said so). loadPins' own
// answer is false when overtaken, the light poll's cue to read that revision again (docs/handbook/build-sync.md §자동
// 동기화 (가벼운 meta 폴링)), so a caller that waits for the list itself reads it with this.
async function loadPinsNow(): Promise<boolean> {
  const since = PINS_LOAD_SEQ;
  await loadPins();
  return PINS_APPLIED_SEQ > since;
}

/** Only an applied snapshot with two network answers can confirm a write or withdrawal. */
function serverPinsCurrent(): boolean {
  return SERVER_ACTIVE_PIN_IDS !== null;
}

/** Active ids as received, including hidden rows. A cached half or no applied pair leaves no server evidence. */
function serverActivePinIds(): ReadonlySet<number> | null {
  return SERVER_ACTIVE_PIN_IDS;
}

/** A later applied read can supply the proof, provided neither half of its snapshot is a stored copy. */
async function loadServerPins(): Promise<boolean> {
  return (await loadPinsNow()) && serverPinsCurrent();
}
// One tab selection survives changes between the panel and the sheet.
type SheetSection = 'open' | 'review' | 'done';
const sheetOffsets = { open: 0, review: 0, done: 0 };

function sectionVisible(key: SheetSection) {
  return SECTION_OPEN[key];
}

function currentSection(): SheetSection {
  return SECTION_OPEN.review ? 'review' : SECTION_OPEN.done ? 'done' : 'open';
}

/** Every tab's list at its top, the one on screen and those opened next. */
function listsFromTop() {
  Object.assign(sheetOffsets, { open: 0, review: 0, done: 0 });
  listScroller().scrollTop = 0;
}

function chooseSheetSection(key: SheetSection) {
  if (sectionVisible(key)) return;
  if (SIDE_OPEN) sheetOffsets[currentSection()] = listScroller().scrollTop;
  selectSection(key);
}

/** The row of tools while the find is open: its field in place of the order and the two icons (list.css). */
function drawFindTools(any: boolean) {
  $('#list-tools').classList.toggle('finding', FIND.open);
  $('#list-find').hidden = !FIND.open;
  $('#find-open').hidden = FIND.open || !any;
}
function drawSheetTabs(open: number, review: number, done: number) {
  const group = $('#sheet-tabs');
  const counts = { open, review, done };
  const sheetSection = currentSection();
  $('#list').dataset.section = sheetSection;
  for (const button of group.querySelectorAll('button')) {
    const key = button.dataset.sec;
    if (key !== 'open' && key !== 'review' && key !== 'done') continue;
    const checked = key === sheetSection;
    button.setAttribute('aria-checked', String(checked));
    button.classList.toggle('on', checked);
    const badge = button.querySelector('b');
    button.classList.toggle('none', finding() && !counts[key]);
    if (badge) {
      const total = counts[key];
      if (key === 'done') badge.hidden = !finding(); // at rest the tab only leads to the archive
      badge.textContent = total > 99 ? '99+' : String(total);
    }
  }
  roveSegment(group);
  $('#sheet-empty').hidden =
    finding() ||
    !!counts[sheetSection] ||
    offersIn(sheetSection) ||
    (sheetSection === 'open' && (!$('#empty').hidden || !!OPEN_ALL.length));
}

// [검토 M] and a review message's [보기]: the review section, opened and scrolled to; its dot goes
// (seen).
function gotoReview() {
  noticeSeen(NOTICE_DOT.RV);
  if (!listReview().length && REVIEW_ALL.length && multiDoc()) setShowAll(true);
  chooseSheetSection('review');
  drawPins();
  setSide(true);
  requestAnimationFrame(() => {
    const section = $('#sec-review');
    if (section && !section.hidden) section.scrollIntoView({ block: 'start', behavior: scrollMotion() });
  });
}
function toggleSection(key: string | undefined) {
  if (key !== 'open' && key !== 'review' && key !== 'done') return;
  if (key === 'review') noticeSeen(NOTICE_DOT.RV);
  if (sectionVisible(key)) return;
  chooseSheetSection(key);
  drawPins();
  listScroller().scrollTop = sheetOffsets[key];
}
// Redraws the pin panel from the lists (sections, counts, the Trash count, a reply in progress, the undo rows and notes
// and the banners of platform/notices.ts, keeping a focus that was in one) - and, while the changes view shows a pin,
// its guide line's buttons, whose [확인] follows that pin's state (drawPinGuideActions). The status line's review
// arrivals follow the review list it draws: those whose pins left it go, with [검토 M]'s dot (dropStaleReview).
/** Reads what the find holds, over every pin and as the tabs may list them now. */
function findPins() {
  readFind(OPEN_ALL.concat(REVIEW_ALL, DONE_ALL), () =>
    (MENTION_ONLY ? OPEN_ALL.concat(REVIEW_ALL).filter(mentionsMe) : listOpen().concat(listReview())).concat(
      listDone(),
    ),
  );
}
// A redraw waiting for a syllable to end (composingInCard), and how long typing must rest before it runs: the next
// syllable starts in the same key press or the one after, and a redraw there would cut that one.
let DRAW_WAITS = false;
const DRAW_REST_MS = 500;
/** Whether an input method is composing in the list's reply or edit card, or the key that ended its composition still
 * holds the field (imeHeldIn). A redraw takes the card off the page and puts it back, which ends the composition: the
 * syllable stays cut and its next letter starts another. */
function composingInCard(): boolean {
  const field = imeOpen() ? document.activeElement : imeHeldIn();
  return (
    field instanceof Element &&
    !!field.closest('#list') &&
    (!!REPLY?.el.contains(field) || !!EDITOR.current?.el.contains(field))
  );
}
/** Run the redraw that waited, unless a syllable is being composed again. */
function drawWaited() {
  if (DRAW_WAITS && !composingInCard()) drawPins();
}
IME_ON_FREE.push(() => setTimeout(drawWaited, DRAW_REST_MS));
document.addEventListener('compositionend', () => {
  if (DRAW_WAITS) setTimeout(drawWaited, DRAW_REST_MS);
});
/** Redraw active lists and retain the live editor, even when a rival close moved its pin out of the open list. Waits
 * while a syllable is being composed in that editor. */
function drawPins() {
  DRAW_WAITS = composingInCard();
  if (DRAW_WAITS) return;
  dropStaleReview();
  findPins();
  // the rows in the list's view: one of them is put back where it stood once the cards are drawn (lazyCards)
  const keep = listKeep();
  const openListed = listOpen(),
    doneListed = listDone(),
    droppedListed = listDropped();
  // a focus in an undo row or note, given back once they are drawn again (drawOffers)
  const keptNoticeFocus = noticeFocus();
  // The '나를 부른 핀' filter: only the open/awaiting-review pins across every document that @-tagged me (a
  // cross-document inbox).
  const mentioningMe = OPEN_ALL.concat(REVIEW_ALL).filter(mentionsMe),
    mentionFilter = $('#mention-filter');
  if (MENTION_ONLY && !mentioningMe.length) setMentionOnly(false);
  mentionFilter.hidden = !mentioningMe.length;
  mentionFilter.setAttribute('aria-pressed', String(MENTION_ONLY));
  setHtml(mentionFilter, html`${lucideIcon('at-sign')}${mentioningMe.length}`);
  mentionFilter.setAttribute('aria-label', translateTemplate('나를 부른 핀 {n}', { n: mentioningMe.length }));
  // What the tab may list, and what of it the find keeps (pins/flow-find.ts).
  const openShown = MENTION_ONLY ? OPEN_ALL.filter(mentionsMe) : openListed,
    openFound = foundIn(openShown);
  // If the cursor was in the reply input field or the edit card's note, it's restored to that position after redrawing
  // (so auto-sync redrawing the list, or a layout change redrawing the cards, never interrupts typing).
  const replyField = REPLY && replyNote(REPLY),
    replyFocus =
      replyField && document.activeElement === replyField ? [replyField.selectionStart, replyField.selectionEnd] : null;
  // The edit card's note or suggested-edit field keeps its focus and selection the same way.
  const active = document.activeElement,
    editField =
      EDITOR.current &&
      active instanceof HTMLTextAreaElement &&
      EDITOR.current.el.contains(active) &&
      active.matches('.e-note,.e-sg-text')
        ? active
        : null;
  // Keep typing on the same card if a poll moves it to another tab.
  if (replyFocus && REPLY && replyField?.closest('#list')) openSectionFor(REPLY.id);
  const editArea = editField,
    editFocus = editArea ? [editArea.selectionStart, editArea.selectionEnd] : null,
    cardFocus = cardFocusKeep();
  drawSectionHead(
    'open',
    translate(MENTION_ONLY ? '나를 부른 열린 핀' : SHOW_ALL && multiDoc() ? '모든 문서의 열린 핀' : '열린 핀'),
    openShown.map((pin) => pin.id),
    OPEN_ALL.map((pin) => pin.id),
    sectionVisible('open'),
  );
  const allDocsButton = $('#all-docs');
  allDocsButton.setAttribute('aria-pressed', String(SHOW_ALL));
  setHtml(allDocsButton, html`${SHOW_ALL ? lucideIcon('check') : ''}${translate('모든 문서')}`);
  const reviewShown = MENTION_ONLY ? REVIEW_ALL.filter(mentionsMe) : listReview(),
    reviewFound = foundIn(reviewShown);
  setPinListCounts(openShown.length, reviewShown.length);
  docTitle(true);
  $('#side-n').textContent = String(openShown.length);
  applySide();
  // In compact, the Trash is a row in [⋯] with its count. On desktop the Trash is the link under the list.
  const trashCount = droppedListed.filter((pin) => !PURGING.has(pin.id)).length;
  $('#m-trash-n').textContent = String(trashCount);
  $('#trash-link').textContent = translateTemplate('휴지통 {n}', { n: trashCount });
  $('#trash-link').hidden = !trashCount;
  $('#empty').hidden = openShown.length > 0 || OPEN_ALL.length > 0 || REVIEW_ALL.length > 0 || !!EDITOR.current;
  // Empty list: the header's count already says it - a separate '아직 없습니다.' line is never added too. Only a note
  // that another document has pins is left.
  const openCards = new Map<number, string>(),
    reviewCards = new Map<number, string>();
  drawCards(
    $('#pins'),
    openFound.length
      ? cardRows(openFound, 'open', openCards)
      : html`${cardRows([], 'open')}${!finding() && multiDoc() && !SHOW_ALL && OPEN_ALL.length ? html`<div class="dim list-empty">${translateTemplate('이 문서에는 없습니다 · 다른 문서에 {n}건', { n: OPEN_ALL.length })}</div>` : ''}`,
    openCards,
  ); // with no card, an undo row still gets its slot (cardRows)
  if (EDITOR.current) {
    const slot = findMaybe(document, '#pins .edit-slot', HTMLElement);
    if (slot) slot.replaceWith(EDITOR.current.el);
    else $('#pins').appendChild(EDITOR.current.el);
    renderEdit();
    if (editFocus && editArea && document.contains(editArea)) {
      editArea.focus();
      try {
        editArea.setSelectionRange(editFocus[0], editFocus[1]);
      } catch (error) {}
    }
  }
  // Awaiting-review section: between open pins and done. Hidden when empty - but not while a confirm's undo row stands
  // in it (offersIn). The card looks the same as an open pin (thread/replies); only the actions are [확인]/[답글].
  $('#sec-review').hidden = !reviewShown.length && !offersIn('review');
  drawSectionHead(
    'review',
    translate('검토 대기'),
    reviewShown.map((pin) => pin.id),
    REVIEW_ALL.map((pin) => pin.id),
    sectionVisible('review'),
  );
  // result rows while the section picks (pins/view-review-pick.ts)
  if (!drawReviewPick(reviewFound, sectionVisible('review'), reviewShown))
    drawCards($('#review-pins'), cardRows(reviewFound, 'review', reviewCards), reviewCards);
  drawOrderControl(
    (sectionVisible('open') && openShown.length > 0) || (sectionVisible('review') && reviewShown.length > 0),
  );
  // Done section: hidden header and all if empty. The header stays stuck to the top while scrolling.
  $('#sec-done').hidden = !doneListed.length;
  drawSectionHead(
    'done',
    translate('완료'),
    doneListed.map((pin) => pin.id),
    DONE_ALL.map((pin) => pin.id),
    sectionVisible('done'),
  );
  const doneRows = foundIn(doneListed).slice().reverse();
  const openCount = foundCount(openShown),
    reviewCount = foundCount(reviewShown),
    doneCount = foundCount(doneListed);
  setFind({ counts: { open: openCount, review: reviewCount, done: doneCount } });
  drawFindTools(!!(openShown.length + reviewShown.length + doneListed.length));
  drawSheetTabs(openCount, reviewCount, doneCount);
  // what the list leaves out: nothing while it lists every document (listOpen), so there is nothing to lead to
  const elsewhere = MENTION_ONLY || (multiDoc() && !SHOW_ALL);
  drawFindNone(currentSection(), elsewhere ? FIND.hits.size - openCount - reviewCount - doneCount : 0);
  if (!drawDoneRead(doneRows, sectionVisible('done'), doneListed.length) && sectionVisible('done')) {
    if (doneRows.length || finding()) drawDoneRows(doneRows, doneCard);
    else setHtml($('#done-list'), html`<div class="dim">없습니다.</div>`);
  }
  if ($('#trash').open) drawTrash();
  syncMarkReview();
  if (REPLY) {
    const slot = document.querySelector('#list .reply-slot');
    if (slot && !REPLY.el.closest('.mark-review')) slot.replaceWith(REPLY.el);
    renderReplyOutcome(); // the pin may have changed state meanwhile
    if (replyFocus && replyField && document.contains(replyField)) {
      replyField.focus();
      try {
        replyField.setSelectionRange(replyFocus[0], replyFocus[1]);
      } catch (error) {}
    }
  }
  seatCardChanges();
  drawOffers(keptNoticeFocus);
  drawBanners();
  syncPinWalk();
  lazyCards(keep);
  keepPinAcrossBands();
  cardFocusBack(cardFocus);
  paintFound();
  if (REVISION_VIEW.target) drawPinGuideActions();
}
// A press on the order control: the list is drawn in that order, remembered for this browser, with the control where it
// stood under the pointer - a card kept in place (lazyCards) would scroll it away - and its button keeps the focus (it
// is not redrawn).
/** @param order - a LIST_ORDER value */
function setListOrder(order: string | undefined) {
  const next = listOrderOf(order);
  if (next === ORDER) return;
  setOrder(next);
  savePrefs({ order: next });
  const control = $('#list-order'),
    y = control.getBoundingClientRect().top;
  drawPins();
  listScroller().scrollTop += control.getBoundingClientRect().top - y;
}
/** Where the focus was in the pin lists before a redraw, and what finds a place for it in the new drawing. */
interface ListFocus {
  /** The focused element itself: an edit card or reply box that stays open is put back with it. */
  readonly el: HTMLElement;
  /** The section's box and in it the pin of the card or done row; '' for an edit card whose pin left the open list. */
  readonly box: HTMLElement;
  readonly id: string;
  /** The edit card or the reply box it was inside, or null: one that stays open is drawn again in place. */
  readonly form: HTMLElement | null;
  /** In a form, the controls of it that do what it did, and which of them. */
  readonly own: string;
  readonly at: number;
  /** The controls of the card that do what it did - in a form, the button that opens the form - and which of them. */
  readonly controls: string;
  readonly i: number;
  /** The card beside, for one that goes (cardNeighbour). */
  readonly beside: number | null;
}
/** The focus in the lists before they are drawn again - a poll, someone's change, a card's own action - or null when it
 * is elsewhere. The result rows keep theirs themselves (findRowFocus). */
function cardFocusKeep(): ListFocus | null {
  const focused = focusedElement(),
    box = focused ? findClosest(focused, '#pins,#review-pins,#done-list', HTMLElement) : null;
  if (!focused || !box) return null;
  const doing = (act: string | undefined) => (act ? '[data-act="' + CSS.escape(act) + '"]' : ''),
    row = findClosest(focused, '.pin.card,.arc-row', HTMLElement),
    form = findClosest(focused, '.edit,.reply-box', HTMLElement),
    own = form ? doing(focused.dataset.act) : '';
  if (!row && !form) return null;
  const controls = form ? 'button' + doing(form.matches('.edit') ? 'edit' : 'reply-open') : doing(focused.dataset.act);
  return {
    el: focused,
    box,
    id: row?.dataset.id || '',
    form,
    own,
    at: form && own ? findAll(form, own, HTMLElement).indexOf(focused) : 0,
    controls,
    i: form || !row || !controls ? 0 : findAll(row, controls, HTMLElement).indexOf(focused),
    beside: cardNeighbour(focused),
  };
}
/**
 * Give a focus that fell with the old drawing (cardFocusKeep) its place in the new one: the same control of the same
 * card, and of its edit card or reply box while that is open. By keyboard also where that control is gone: a closed edit card's or reply box's is the button that opens it, a
 * button that went with its press leaves the card's number, a card that left the section the number of the card beside,
 * and with none left the tab of the list. After a click the focus stays where it fell, as the next key is as likely
 * meant for the pages. A focus that is somewhere again (a field's above, a notice's) stays there.
 */
function cardFocusBack(kept: ListFocus | null) {
  const fell = () => !document.activeElement || document.activeElement === document.body,
    byPointer = document.documentElement.dataset.input === 'pointer';
  if (!kept || !fell()) return;
  if (document.contains(kept.el)) kept.el.focus({ preventScroll: true });
  if (fell() && kept.form && kept.own && document.contains(kept.form)) {
    const again = findAll(kept.form, kept.own, HTMLElement);
    (again[kept.at] || again[0])?.focus({ preventScroll: true });
  }
  if (!fell() || (kept.form && byPointer)) return;
  const row = kept.id
      ? findMaybe(kept.box, ':is(.pin.card,.arc-row)[data-id="' + CSS.escape(kept.id) + '"]', HTMLElement)
      : null,
    same = row && kept.controls ? findAll(row, kept.controls, HTMLElement) : [];
  (same[kept.i] || same[0])?.focus({ preventScroll: true });
  if (!fell() || byPointer) return;
  if (row) focusCard(Number(kept.id));
  else if (kept.beside !== null) focusCard(kept.beside);
  if (fell()) findMaybe($('#sheet-tabs'), '[aria-checked=true]', HTMLElement)?.focus({ preventScroll: true });
}
// Location estimation (.est, dashed) is judged by the server and carried as est in /api/pins (pin_est - comparing the
// manuscript fingerprint of the build the pin was placed on with the current build). The viewer does not judge it by
// wall clock - the browser's time zone, a note-only edited_at and a pin placed on a stale PDF would all mislead it -
// and renders the value it is given.
function isEstimated(pin: Pin) {
  return pin.est === true;
}
document.addEventListener('keydown', markTabKey, true);
$('#left').addEventListener('focusin', (event: FocusEvent) => {
  const badge = event.target;
  if (!MARK_TAB || !(badge instanceof HTMLElement) || !badge.matches('.mark button.mark-jump')) return;
  markReveal(badge);
});
// The overlay panel slides in and out by its offset, its size unchanged (responsive.css mid-panel-in, side-panel.css
// side-in): the observer hears of the panel only while it is still off the pages, so the slide's end asks again.
$('#right').addEventListener('animationend', (event: AnimationEvent) => {
  if (event.target === event.currentTarget) markCoversMoved();
});
let MARK_COVER_TICK = 0;
// Keep the review reachable without attributing the old rectangle to unrelated text.
// Retain buttons across repaints so polling cannot steal keyboard focus.
function unplacedReviews(pins: Pin[]) {
  const groups = new Map<string, { page: number; figure: boolean; ids: number[] }>();
  for (const pin of pins) {
    if (reviewPending(pin)) continue;
    const figure = pin.el && currentFigurePage(pin);
    const page = figure || pin.page;
    const key = (figure ? 'figure:' : 'old:') + page;
    const group = groups.get(key) || { page, figure: !!figure, ids: [] };
    group.ids.push(pin.id);
    groups.set(key, group);
  }
  for (const row of $$('#doc .review-unplaced')) {
    if (!(row instanceof HTMLElement)) continue;
    const key = row.dataset.group || '';
    if (groups.get(key)?.ids.join(',') === row.dataset.ids) groups.delete(key);
    else row.remove();
  }
  for (const [key, { page, figure, ids }] of groups) {
    const wrapper = (document.getElementById('p' + page) || document.getElementById('p1'))?.parentElement;
    if (!wrapper) continue;
    const row = document.createElement('div');
    row.className = 'review-unplaced';
    row.dataset.page = String(page);
    row.dataset.ids = ids.join(',');
    row.dataset.group = key;
    setHtml(
      row,
      html`<span>${figure ? translateTemplate('{page}쪽 그림 · 세부 위치 미확인', { page }) : translateTemplate('이전 {page}쪽 · 위치 미확인', { page })}</span>${ids.map((id) => html`<button type="button" class="badge-review" data-act="mark-jump" data-id="${id}" aria-label="${translateTemplate('검토 핀 #{id} 열기', { id })}">#${id}</button>`)}`,
    );
    wrapper.appendChild(row);
  }
}

/** One mark a page takes: its pin, its classes, its box as fractions of the page, and on a pin's first one its number. */
interface WantedMark {
  pin: number;
  look: string;
  frac: number[];
  number: Html | null;
}
// What the marks on each page were drawn from.
const MARKS_DRAWN = new WeakMap<Element, string>();
/** Whether a page still holds the marks it is to take, as they were drawn: all of them, in their order, and nothing put
 * on the page over them since. */
function holdsMarks(page: Element, old: Element[], marks: readonly WantedMark[]): boolean {
  if (old.length !== marks.length || MARKS_DRAWN.get(page) !== JSON.stringify(marks)) return false;
  return old.every((mark, index) => mark.nextElementSibling === (old[index + 1] ?? null));
}
/** Put each page's marks up in the order given, over what the page holds, and take every other mark down. A page that
 * holds its marks already keeps them, without what a pointer or a jump had lit on them: made anew for a change on one
 * page, the thousands of marks of a book had the browser lay the whole document out again each time. */
function placeMarks(wanted: ReadonlyMap<HTMLElement, WantedMark[]>) {
  const drawn = new Map<HTMLElement | null, HTMLElement[]>();
  for (const mark of findAll(document, '.mark', HTMLElement)) {
    const onPage = drawn.get(mark.parentElement) ?? [];
    drawn.set(mark.parentElement, onPage);
    onPage.push(mark);
  }
  const kept = new Set<HTMLElement>();
  for (const [page, old] of drawn) {
    const marks = page && wanted.get(page);
    if (page && marks && holdsMarks(page, old, marks)) {
      kept.add(page);
      old.forEach((mark) => mark.classList.remove('hi', 'flash'));
    } else old.forEach((mark) => mark.remove());
  }
  for (const [page, marks] of wanted) {
    if (kept.has(page)) continue;
    for (const { pin, look, frac, number } of marks) {
      const mark = document.createElement('div');
      mark.className = look;
      mark.dataset.pin = String(pin);
      mark.dataset.fx = String(frac[0]);
      Object.assign(mark.style, {
        left: frac[0] * 100 + '%',
        top: frac[1] * 100 + '%',
        width: frac[2] * 100 + '%',
        height: frac[3] * 100 + '%',
      });
      if (number) setHtml(mark, number);
      page.appendChild(mark);
    }
    MARKS_DRAWN.set(page, JSON.stringify(marks));
  }
}

// Draws the marks of this document's open and awaiting-review pins, one element per piece of each pin's mark: the boxes
// the server computed for a LaTeX line pin's range, where a figure pin's element is now, else where the pin was pinned
// (pinPieces), then decides each badge's side (markBadgeSides) and puts a save's or an append's undo chip back on its
// mark (drawChips). A pin without a usable box, a line pin that could only be drawn where it was pinned on an older PDF
// (pastPlace) without a fresh quote match, and a piece on a page that is not on screen draw nothing.
/** Draw native, named pin badge buttons at the current mark coordinates, preserving mark and undo-chip geometry. */
// A pin a page verdict line shows (isShownOnLine) draws no page-size box: the line under its page says it
// (drawPageVerdicts, first).
function marks() {
  if (isMarkdownDoc()) {
    syncReviewRoute(null);
    drawPinMarks();
    if (!$('#md')) drawChips(); // the source is still being read: an undo waits in the status line, not out of reach
    return;
  } // the Markdown surface marks its lines (markdown/view.ts)
  // The passages a [보기] has lit (flashPassage) outlive the redraw: one follows the opening of every PDF with estimated
  // pins, and would put the light out as it comes on.
  const lit = $$('.reading-passage').map((passage) => ({ passage, page: passage.parentElement }));
  const undo = noticeFocus(), // on a save's undo: it leaves the page with its mark, and the focus with it
    badge = badgeFocus();
  const wanted = new Map<HTMLElement, WantedMark[]>();
  pinVerdicts().drawLines();
  // Awaiting-review pins are also drawn as blue marks - so the reviewer can see right there what was fixed (unrelated
  // to an open pin's overlap/editing). A figure pin is drawn where the server found its element in this build (see
  // pinPlace), and a found element is no estimate.
  const missing: Pin[] = [];
  const unplaced: Pin[] = [];
  PINS.concat(REVIEW_ALL.filter((pin) => pdoc(pin) === DOC)).forEach((pin) => {
    if (pinVerdicts().shownOnLine(pin)) return;
    if (pin.el && isElementLost(pin) && pinState(pin) === PIN_STATE.REVIEW) {
      unplaced.push(pin);
      return;
    }
    const disputed = disputedRow(pin);
    const past = pastPlace(pin);
    const paragraph =
      past && !pin.quote && pin.kind === 'paragraph' && !!pin.anchor?.head && pinState(pin) === PIN_STATE.REVIEW;
    const collapsed = pin.quote && !QUOTE_OPEN.has(pdoc(pin) + ':' + pin.id);
    const reading = disputed
      ? rowQuote(pin, disputed)
      : paragraph || ((past || (pin.est && collapsed)) && pin.quote)
        ? recoveredQuote(pin)
        : null;
    if ((disputed || past) && !reading) {
      if (paragraph || (past && pin.quote)) missing.push(pin);
      if (pinState(pin) === PIN_STATE.REVIEW) unplaced.push(pin);
      return;
    }
    // The pieces come page by page and then down each page, and the pages stand in that order on screen: the first one
    // drawn is this pin's first .mark in the document. That is the piece the number badge goes on - one badge for the
    // pin - and the one every lookup of its mark finds: its undo chip (drawChips), [보기] (jumpPin) and its tooltip.
    const focus =
      reading ||
      (typeof pin.quote === 'string' && (pin.via || pin.kind === 'region') && !QUOTE_OPEN.has(pdoc(pin) + ':' + pin.id)
        ? pinQuotePieces(pin)
        : null);
    // Keep an uncertain range visible without painting the entire paragraph as selected.
    const sentence = !!reading && !disputed && estimatedSentence(pin);
    const rangeOnly = !focus && pin.est && collapsed && isTextSelection(pin);
    if (rangeOnly) missing.push(pin);
    const places = (focus || pinPieces(pin)).flatMap((piece) => {
      const page = document.getElementById('p' + piece.page);
      return page ? [{ page, frac: piece.frac }] : [];
    });
    if (!places.length) {
      if (pinState(pin) === PIN_STATE.REVIEW) unplaced.push(pin);
      return;
    }
    const est = isEstimated(pin) && !hasMark(pin),
      lost = pin.stale || isElementLost(pin);
    const note = String(pin.note || '')
        .replace(/\s+/g, ' ')
        .trim(),
      letters = [...note]; // cut in code points, never inside an emoji
    const tip =
      '#' +
      pin.id +
      ' · ' +
      (note ? (letters.length > 60 ? letters.slice(0, 60).join('') + '…' : note) : translate('(메모 없음)')) +
      (sentence
        ? ' · ' + translate('문맥으로 추정한 문장')
        : rangeOnly
          ? ' · ' + translate('원문 범위만 확인됨 · 정확한 구절을 찾지 못했습니다')
          : est
            ? ' ' + translate('(PDF가 새로 만들어져 위치는 추정입니다)')
            : '') +
      (isElementLost(pin) ? ' · ' + translate('요소 잃음') : '');
    places.forEach((place, index) => {
      const look =
        'mark' +
        (sentence ? ' sentence' : focus && pin.quote ? ' quoted' : '') +
        (rangeOnly ? ' range-only' : '') +
        (lost ? ' st' : '') +
        (est ? ' est' : '') +
        (pinState(pin) === PIN_STATE.REVIEW ? ' rv' : '') +
        // the pin whose badge is under the hand stands back while it is being placed again (pdf/input-selection.ts)
        (movingPin() === pin.id ? ' moving' : '');
      const number =
        index === 0
          ? html`<button type="button" class="mark-jump${pin.id >= 100 ? ' long-id' : ''}" translate="no" data-act="mark-jump" data-id="${pin.id}" aria-label="${badgeName(pin)}" data-tip="${tip}">${pin.id}</button>`
          : null;
      const onPage = wanted.get(place.page) ?? [];
      wanted.set(place.page, onPage);
      onPage.push({ pin: pin.id, look, frac: place.frac, number });
    });
  }); // the tip carries the note
  placeMarks(wanted);
  syncReviewRoute(unplaced);
  if (unplaced.length || $$('#doc .review-unplaced').length) unplacedReviews(unplaced);
  if (missing.length)
    void recoverQuotes(missing, () => {
      drawPins();
      marks();
    });
  markBadgeSides();
  drawChips(undo);
  badgeRefocus(badge);
  // Last, so that every lookup above finds a pin's own mark; not on another build's pages, where they say nothing, nor
  // for a pin that is gone.
  for (const { passage, page } of lit)
    if (
      page?.isConnected &&
      passage.getAttribute('data-build') === META?.pages_build &&
      findAnyPin(Number(passage.getAttribute('data-pin')))
    )
      page.appendChild(passage);
}
// Clicking a badge -> scroll to the card + .cur highlight + a 1.2-second flash. The highlight is never left on - it
// releases, so it does not stay on the card until the next click. A folded list stays folded until the reader follows the
// card link in the badge preview. Expands the section that holds pin id if it is collapsed (a mark click, a
// notification, [검토 대기 N]). Returns true if it changed.
function openSectionFor(id: number | null) {
  const pin = findAnyPin(id);
  if (!pin) return false;
  if (finding() && !foundIn([pin]).length) {
    setFind({ guest: pin.id });
    drawPins();
  }
  const state = pinState(pin),
    key = state === PIN_STATE.REVIEW ? 'review' : state === PIN_STATE.DONE ? 'done' : 'open';
  if (sectionVisible(key)) return false;
  chooseSheetSection(key);
  return true;
}
// A walk opens one compact card at a time. Preserve cards expanded separately, edits and replies.
let openedForReading: number | null = null;
function revealCard(id: number | null, following = false) {
  const pin = findAnyPin(id);
  let redraw = openSectionFor(id);
  if (MENTION_ONLY && pin && !mentionsMe(pin)) {
    setMentionOnly(false);
    redraw = true;
  }
  setSide(true);
  if (LAYOUT !== LAYOUT_MODE.WIDE && pin && pinState(pin) !== PIN_STATE.DONE) {
    if (following && openedForReading !== id) {
      const previous = openedForReading;
      openedForReading = OPEN_CARDS.has(id) ? null : id;
      if (previous !== null && previous !== EDITOR.current?.id && previous !== REPLY?.id)
        redraw = OPEN_CARDS.delete(previous) || redraw;
    }
    if (!OPEN_CARDS.has(id)) {
      OPEN_CARDS.add(id);
      redraw = true;
    }
  }
  if (redraw) drawPins();
}
function jumpToCard(id: number | null) {
  if (openSectionFor(id)) drawPins();
  const cardElement = findMaybe(document, '.pin[data-id="' + id + '"],.rv-row[data-id="' + id + '"]', HTMLElement);
  if (!cardElement) return; // a result row while the review section picks
  revealListRow(cardElement);
  $$('.pin.cur').forEach((other) => {
    if (other !== cardElement) other.classList.remove('cur');
  });
  clearTimeout(cardElement._curT);
  cardElement.classList.remove('flash');
  void cardElement.offsetWidth;
  cardElement.classList.add('cur', 'flash');
  cardElement._curT = setTimeout(() => cardElement.classList.remove('cur', 'flash'), 1200);
}
// A '#12' link in text: expands and scrolls to that pin's card/archive row, then flashes it. If it's on another
// document, '모든 문서' is turned on.
/** @param [focus] - by keyboard: the focus goes to the card (its number) */
function gotoPinRef(id: number, focus?: boolean) {
  const pin = findAnyPin(id);
  if (!pin) {
    if (DROPPED.some((dropped) => dropped.id === id)) openTrash(id);
    return;
  }
  const state = pinState(pin);
  if (multiDoc() && DOC && pdoc(pin) !== DOC) setShowAll(true);
  openSectionFor(id);
  if (state !== PIN_STATE.DONE) OPEN_CARDS.add(id);
  setSide(true);
  drawPins();
  requestAnimationFrame(() => {
    const row = findMaybe(
      document,
      '.pin[data-id="' + id + '"],.arc-row[data-id="' + id + '"],.rv-row[data-id="' + id + '"]',
      HTMLElement,
    );
    if (!row) return;
    revealListRow(row);
    row.classList.remove('flash');
    void row.offsetWidth;
    row.classList.add('flash');
    clearTimeout(row._flT);
    row._flT = setTimeout(() => row.classList.remove('flash'), 1200);
    if (focus) focusCard(id);
  });
}
// The pin id beside the card or done row that holds the control - the next one in its section, else the one before - or
// null: where the focus goes when that card leaves (cardFocusBack).
function cardNeighbour(control: HTMLElement): number | null {
  const cards = '.pin.card,.arc-row',
    cardElement = control.closest(cards);
  if (!cardElement) return null;
  let next = cardElement.nextElementSibling;
  while (next && !next.matches(cards)) next = next.nextElementSibling;
  let previous = cardElement.previousElementSibling;
  while (previous && !previous.matches(cards)) previous = previous.previousElementSibling;
  const neighbour = next || previous;
  return neighbour instanceof HTMLElement ? Number(neighbour.dataset.id) : null;
}
// Puts the focus on pin id's card - its number or, on a compact card, its link - when it is drawn.
function focusCard(id: number) {
  const targets = findAll(
    document,
    '.pin[data-id="' +
      id +
      '"] .go-all,.pin[data-id="' +
      id +
      '"] .n.go,.arc-row[data-id="' +
      id +
      '"] .n,.rv-row[data-id="' +
      id +
      '"] input:not(:disabled),.rv-row[data-id="' +
      id +
      '"] .rv-act',
    HTMLElement,
  );
  // the compact card's link stands in place of the number (cards.css)
  (targets.find((target) => target.getClientRects().length) || targets[0])?.focus({ preventScroll: true });
} // a result row (pins/view-review-pick.ts): its box, or its first link when the box is off
function focusPageReview(id: number) {
  clearPassage();
  selectReviewStop(id);
  if (pinVerdicts().jumpToLine(id)) return;
  const button = findMaybe($('#doc'), '[data-act="mark-jump"][data-id="' + id + '"]', HTMLElement);
  const target = button?.closest('.mark');
  if (target instanceof HTMLElement) placeReadingMark(target);
  else if (button) placeReadingMark(button);
}

// Scrolls the mark of pin id into view and flashes it (switching to the pin's document first) - its first piece, where
// its badge stands, when the mark is drawn as several. A page is a fallback only when it still describes the pin;
// a mark withheld because the PDF changed must not send the reader to an old page number.
function jumpPin(id: number) {
  if (viaDoc(id, jumpPin)) return;
  const pin =
    PINS.find((x) => x.id === id) ||
    REVIEW_ALL.find((x) => x.id === id && pdoc(x) === DOC) ||
    DONE_ALL.find((x) => x.id === id && pdoc(x) === DOC);
  if (!pin) {
    const reviewed = REVIEW_ALL.find((listed) => listed.id === id);
    if (reviewed && !docInfo(pdoc(reviewed))) {
      lineNote(translateTemplate('핀 #{id}의 문서가 현재 목록에 없습니다.', { id }), NOTICE_KIND.INFO);
      return;
    }
    if (reviewed) {
      const docKey = pdoc(reviewed),
        opening = switchDoc(docKey, { retry: () => jumpPin(id) }),
        visit = SWITCHSEQ;
      opening.then(() => {
        if (DOC === docKey && visit === SWITCHSEQ) jumpPin(id);
      });
    }
    return;
  }
  if (document.body.classList.contains('revision-open')) setViewMode(VIEW_MODE.MANUSCRIPT);
  if (pinVerdicts().jumpToLine(id)) return; // a pin its page verdict line shows: the line
  marksShow(); // the way to a mark shows the marks (pins/input-hide-marks.ts)
  if (isMarkdownDoc()) {
    jumpToPinLines(id, historyLines);
    return;
  } // its first line on the Markdown surface
  clearPassage();
  const mark = findMaybe(document, '.mark[data-pin="' + id + '"]', HTMLElement);
  if (
    (pin.el && !hasMark(pin) && (isElementLost(pin) || pin.est)) ||
    (pin.est && !pin.el && (sourceObject(pin) || pin.kind === 'region'))
  ) {
    void readPassage(pin, placeReadingMark);
  } else if (mark?.classList.contains('range-only')) {
    placeReadingMark(mark);
    void readPassage(pin, placeReadingMark);
  } else if (mark) {
    placeReadingMark(mark);
    mark.classList.remove('flash');
    void mark.offsetWidth;
    mark.classList.add('flash');
  } else if (pastPlace(pin) || pinState(pin) === PIN_STATE.DONE) {
    void readPassage(pin, placeReadingMark);
  } else {
    arrivePage(pinPlace(pin).page); // the page's top, or a figure page's figure
  }
}
// Hovering a card highlights its mark - every piece of it - along with any overlapping counterpart marks.
function markIdsFor(pin: Pin) {
  return [pin.id].concat((pin.rel || []).map((entry) => entry.id));
}
$('#pins').addEventListener('mouseover', (event: MouseEvent) => {
  const cardElement = eventElement(event)?.closest('.pin');
  if (!(cardElement instanceof HTMLElement)) return;
  const pin = PINS.find((listed) => listed.id === Number(cardElement.dataset.id));
  if (!pin) return;
  markIdsFor(pin).forEach((id) => {
    document.querySelectorAll('.mark[data-pin="' + id + '"]').forEach((mark) => mark.classList.add('hi'));
  });
});
$('#pins').addEventListener('mouseout', (event: MouseEvent) => {
  const cardElement = eventElement(event)?.closest('.pin');
  if (!(cardElement instanceof HTMLElement)) return;
  const pin = PINS.find((listed) => listed.id === Number(cardElement.dataset.id));
  if (!pin) return;
  markIdsFor(pin).forEach((id) => {
    document.querySelectorAll('.mark[data-pin="' + id + '"]').forEach((mark) => mark.classList.remove('hi'));
  });
});
function watchPinPlacement() {
  // The scroller's height changed (a window, the sheet dragged): the observer's margin follows it.
  if (window.ResizeObserver) {
    const listResize = new ResizeObserver(() => {
      const list = $('#list'),
        width = list.getClientRects().length ? list.clientWidth : 0;
      if (width && width !== LAZY_WIDTH) lazyAgain();
      else if (LAZY_IO && listScroller().clientHeight !== LAZY_HEIGHT) lazyWatch();
    });
    listResize.observe($('#list'));
    listResize.observe($('#right'));
  }
  if (window.ResizeObserver) {
    const coverResize = new ResizeObserver(markCoversMoved);
    for (const selector of MARK_COVERS) {
      const cover = $(selector);
      if (cover) coverResize.observe(cover, { box: 'border-box' });
    }
  }
  // How many of the faces the list is set in are in; the fonts PDF.js adds are not the list's.
  const listFacesIn = () => {
    const listFonts = getComputedStyle($('#list')).fontFamily;
    return [...PAGE_FONTS].filter(
      (face) => face.status === 'loaded' && listFonts.includes(face.family.replace(/^["']|["']$/g, '')),
    ).length;
  };
  let knownFaces = listFacesIn();
  onFontsIn(() => {
    const facesIn = listFacesIn(),
      cameIn = facesIn !== knownFaces;
    knownFaces = facesIn;
    if (cameIn && $$('#list .lazy').length) lazyAgain();
  });
  $('#left').addEventListener(
    'scroll',
    () => {
      if (MARK_COVER_TICK) return;
      MARK_COVER_TICK = requestAnimationFrame(() => {
        MARK_COVER_TICK = 0;
        markCoverSkip(true);
      });
    },
    { passive: true },
  );
  // Clicking a badge scrolls to and flashes the card (never calls pick). The mark box itself has pointer-events:none, so
  // a drag over it still becomes a new selection - only the badge button needs to block mousedown.
  $('#doc').addEventListener(
    'mousedown',
    (event: MouseEvent) => {
      if (eventElement(event)?.closest('.mark [data-act=mark-jump]')) {
        event.stopPropagation();
        event.preventDefault();
      }
    },
    true,
  );
}

// Tapping the note preview on the current manuscript reads it in context. Expanding a different
// document's card, or opening a card while writing, never takes the reader away from their place.
function openCardPreview(id: number) {
  const pin = findAnyPin(id);
  if (
    pin &&
    pdoc(pin) === DOC &&
    (!pastPlace(pin) || recoveredQuote(pin)) &&
    !COMPOSE.current &&
    !EDITOR.current &&
    !REPLY &&
    !document.body.classList.contains('revision-open')
  ) {
    visitPin(id);
    return;
  }
  OPEN_CARDS.add(id);
  drawPins();
}

// A fold can put the same paragraph under a newly opened sheet. Follow the pin through the
// refit only if the reader has not since scrolled away, or visited another document or pin.
let pinAtRest: { band: typeof BAND; visit: number; id: number; top: number; left: number } | null = null;
function keepPinAcrossBands() {
  const spot = pinAtRest;
  if (!spot || spot.band === BAND) return;
  const pane = $('#left');
  if (spot.visit !== SWITCHSEQ || pane.scrollTop !== spot.top || pane.scrollLeft !== spot.left) {
    pinAtRest = null;
    return;
  }
  requestAnimationFrame(() => {
    if (spot !== pinAtRest || spot.visit !== SWITCHSEQ || !document.body.classList.contains('pin-room')) return;
    const mark = findMaybe(document, '.mark.reading-mark[data-pin="' + spot.id + '"]', HTMLElement);
    if (!mark || !mark.getClientRects().length || COMPOSE.current || EDITOR.current || REPLY) return;
    makePinRoom();
    placeReadingMark(mark, true);
    const row = findMaybe(document, '.pin[aria-current=true][data-id="' + spot.id + '"]', HTMLElement);
    if (row) revealListRow(row);
  });
}

// A badge and a card link select the same pair. Keep the card in place if already visible.
// A switch may need a network read, so only its own arrival may move the manuscript.
function visitPin(id: number, fromMark = false, piece?: HTMLElement) {
  const pin = findAnyPin(id);
  if (!pin) return;
  const doc = pdoc(pin);
  if (doc && DOC && doc !== DOC && docInfo(doc)) {
    void switchDoc(doc, { arrive: () => visitPin(id) });
    return;
  }
  pinAtRest = null;
  revealCard(id, true);
  makePinRoom();
  syncPinWalk(id);
  selectReviewStop(id);
  jumpToCard(id);
  if (fromMark && !isMarkdownDoc()) {
    const mark = piece?.isConnected ? piece : findMaybe(document, '.mark[data-pin="' + id + '"]', HTMLElement);
    if (mark) placeReadingMark(mark, true);
    return;
  }
  jumpPin(id);
}

// Aim within the uncovered part of the manuscript. On a zoomed page bring the badge along;
// a mark larger than that space starts at its leading edge, with the number still visible.
function placeReadingMark(mark: HTMLElement, onlyIfCovered = false) {
  const pane = $('#left'),
    area = popoverFreeArea(),
    rect = mark.getBoundingClientRect();
  const badge = mark.querySelector('.mark-jump')?.getBoundingClientRect() || rect;
  const x = Math.min(rect.left, badge.left),
    y = Math.min(rect.top, badge.top),
    right = Math.max(rect.right, badge.right),
    bottom = Math.max(rect.bottom, badge.bottom);
  const edge = 8,
    room = area.bottom - area.top;
  const aside =
    x < area.left || right > area.right
      ? x - area.left - edge - Math.max(0, (area.right - area.left - 2 * edge - (right - x)) / 2)
      : 0;
  const by =
    onlyIfCovered && y >= area.top && bottom <= area.bottom
      ? 0
      : y - area.top - Math.max(edge, Math.min(room * 0.3, room - (bottom - y) - edge));
  if (by || aside) {
    endJumpForScroll();
    pane.scrollBy({ top: by, left: aside, behavior: 'instant' });
  }
  pinAtRest = {
    band: BAND,
    visit: SWITCHSEQ,
    id: Number(mark.dataset.pin),
    top: pane.scrollTop,
    left: pane.scrollLeft,
  };
}

export {
  watchPinPlacement,
  PINS_APPLIED_SEQ,
  drawPins,
  focusCard,
  currentSection,
  listsFromTop,
  findPins,
  gotoPinRef,
  gotoReview,
  focusPageReview,
  jumpPin,
  visitPin,
  openCardPreview,
  jumpToCard,
  loadPeople,
  loadPins,
  loadPinsNow,
  loadServerPins,
  afterPins,
  serverActivePinIds,
  serverPinsCurrent,
  marks,
  revealCard,
  setListOrder,
  toggleSection,
};
