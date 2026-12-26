import { verdictOf } from '../app/rules-pins.ts';
import { VERDICT_PLACE, REQUEST_KIND, ASSIGNEE_AGENT } from '../app/rules-tables.ts';
import type { Visit } from '../app/state.ts';
import { COMPOSE, isFigureKind, META, DOC, DROPPED, captureVisit, currentVisit, findAnyPin } from '../app/state.ts';
import { lookupPinSave, savedPin } from '../composer/api-save.ts';
import { composerQueue } from '../composer/state-seams.ts';
import { savePin } from '../composer/flow-save.ts';
import { refreshDoc } from '../documents/flow-rebuild.ts';
import { docVerdicts, viewerBlocked, isRegion, verdictLabel } from '../documents/state.ts';
import { figureFields } from '../pdf/view-figure.ts';
import { loadServerPins, serverPinsCurrent } from '../pins/flow-list.ts';
import { API_WAIT, api, isRefusal, isApiError } from '../platform/api.ts';
import { focusedElement, findMaybe, searchToPage } from '../platform/dom.ts';
import { translateTemplate, translate, errText } from '../platform/i18n.ts';
import { lineNote, sourceOk, undoNote, settleChip } from '../platform/notices.ts';
import { SECTION_SEEN } from '../platform/prefs.ts';
import { NOTICE_KIND, NOTICE_LIFE, NOTICE_PLACE } from '../platform/tables.ts';
import { hideTip } from '../platform/tooltip.ts';
import { CANCEL_HOLD_MS, cancelVerdictPin, verdictUndo } from './flow-cancel.ts';
import { drawPageVerdicts, showsSavedVerdict } from './flow-line.ts';
import { followSaveWithReason, settleFailedCancelDraft } from './flow-reason-transfer.ts';
import { keepUnboundReason, settleDetachedReason } from './flow-reason.ts';
import {
  whereOfButton,
  isArmedHere,
  ARMED_VERDICT,
  armStillHolds,
  armVerdict,
  refocusVerdictButton,
  disarmVerdict,
  renderVerdictRow,
  pressedAsOf,
  PRESSED_AS,
} from './flow-words.ts';
import {
  type PagePress,
  type PageSaveKey,
  SAVED_LINES,
  SAVING_LINES,
  pageLineSlot,
  NEXT_PRESS,
  PAGE_SAVE_KEYS,
  JUST_SAVED,
  TAKEN_BACK_HOLD,
  KEY_SAVE_OUT,
  LINE_SAVE_ERROR,
  LINE_UNDO_OFFERS,
} from './state-lines.ts';
import { REASON_SESSION } from './state-reason.ts';
import { pageVerdictPins, canCancelVerdict, pageTargetShort, WHOLE_PAGE, currentVerdictOn } from './view-pins.ts';
import { focusLine } from './view-reason.ts';

// A press on a verdict button: a confirm word arms on the first press and saves on the second while what it is bound to
// holds; any other word saves at once - the composer's through savePin, a page line's through pressPageVerdict. how:
// 'key' for a digit key (verdictKey, or one in an empty reason field), 'kb' for a click the keyboard made (Enter or
// Space on the button); a page line's save from either opens its reason popover with the focus.
function verdictPress(button: HTMLElement, how?: string) {
  const key = button.dataset.key || '',
    where = whereOfButton(button),
    page = Number(button.dataset.page) || 0,
    verdicts = docVerdicts(),
    choice = verdicts && verdicts.choices.find((x) => x.key === key);
  if (!choice || button.getAttribute('aria-disabled') === 'true' || viewerBlocked()) return;
  if (where !== VERDICT_PLACE.COMPOSER) {
    pressPageVerdict(choice, page, how);
    return;
  }
  if (choice.confirm && !(isArmedHere(key, where, page) && ARMED_VERDICT && armStillHolds(ARMED_VERDICT))) {
    const focused = focusedElement();
    armVerdict(key, where, page, choice.label, how === 'key');
    refocusVerdictButton(focused && focused.closest('.vd-btns') ? focused : null);
    return;
  }
  disarmVerdict(false);
  hideTip();
  renderVerdictRow();
  if (COMPOSE.current) savePin(key);
} // while the pick runs the row is off (composer.css): nothing is queued

// A press of word `choice` on page `page`'s line, a toggle:
// - While a save on the line is out (SAVING_LINES) the press is the line's next intent: the last press wins
//   (NEXT_PRESS) and is applied when the save is done - a word already current then does nothing. Nothing is dropped
//   and nothing is toggled off meanwhile: the line ends on the last word pressed.
// - The pressed word (the line's current verdict): the person's own open verdict is taken back as [판정 취소] does
//   (cancelVerdictPin, with its [되돌리기]); anyone else's, or a handled one, is not - the status line says why.
//   Pressing a word never makes a second pin of the word that is current. For CANCEL_HOLD_MS after it was taken back
//   (TAKEN_BACK_HOLD), and after its save ended (JUST_SAVED), the same word waits: a double press makes one change, not
//   one and its undoing. A save's own [판정 취소] and [되돌리기] do not wait.
// - Any other word saves (savePageVerdict), a confirm word on its second press.
/** Bind a queued press to its visit. Only server rows can establish which prior verdict or withdrawal it saw. */
function pressPageVerdict(choice: VerdictChoice, page: number, how?: string) {
  if (!META) return;
  const key = choice.key,
    where = VERDICT_PLACE.PAGE,
    armed = isArmedHere(key, where, page) && !!ARMED_VERDICT && armStillHolds(ARMED_VERDICT);
  const arm = () => {
    const focused = focusedElement();
    hideTip(); // no box over the armed word (it says its wait beside it)
    armVerdict(key, where, page, choice.label, how === 'key');
    refocusVerdictButton(focused && focused.closest('.vd-btns') ? focused : null);
  };
  if (SAVING_LINES.has(pageLineSlot(page))) {
    if (choice.confirm && !armed) {
      arm();
      return;
    }
    disarmVerdict(false);
    hideTip();
    NEXT_PRESS.set(pageLineSlot(page), {
      key,
      how: how || '',
      visit: captureVisit(),
      login: META.me.login,
      build: META.pages_build || '',
      visibleId: serverPinsCurrent() ? (currentVerdictOn(DOC, page)?.id ?? 0) : null,
      dropped: serverPinsCurrent() ? DROPPED : [],
    });
    drawPageVerdicts();
    return;
  }
  const cur = (pageVerdictPins().get(page) || [])[0];
  if (cur && verdictOf(cur) === key) {
    const holds = [TAKEN_BACK_HOLD.get(pageLineSlot(page)), JUST_SAVED.get(pageLineSlot(page))];
    if (holds.some((hold) => hold && hold.key === key && hold.until > Date.now())) {
      disarmVerdict(true, true); // all the press does: a click has let a waiting confirm word go by now, a key has not
      return;
    }
    disarmVerdict(false);
    hideTip();
    if (canCancelVerdict(cur)) {
      TAKEN_BACK_HOLD.set(pageLineSlot(page), { key, until: Date.now() + CANCEL_HOLD_MS });
      setTimeout(() => drawPageVerdicts(), CANCEL_HOLD_MS + 20);
      cancelVerdictPin(cur.id, page, !!how, how === 'key');
      return;
    } // by a key: the focus goes to the line's [되돌리기]
    lineNote(
      translateTemplate('지금 판정 #{id} {word} 그대로 · {why} — {target}', {
        id: cur.id,
        word: choice.label,
        target: pageTargetShort(page),
        why:
          pressedAsOf(cur) === PRESSED_AS.HANDLED
            ? translate('처리된 판정은 카드의 [지우기]로 거둡니다')
            : translate('다른 사람의 판정은 여기서 거두지 않습니다'),
      }),
      NOTICE_KIND.INFO,
      null,
      { source: 'pv-press', life: NOTICE_LIFE.TIMER, literal: true },
    );
    showPressedHint(page); // and at the word: the status line is far from the press on a phone
    return;
  }
  if (choice.confirm && !armed) {
    arm();
    return;
  }
  disarmVerdict(false);
  hideTip(); // the box the press's focus armed: the save chip comes over the line (CHIP_WATCH)
  if (how === 'key') KEY_SAVE_OUT.add(pageLineSlot(page));
  savePageVerdict(page, key, !!how);
}

// ---------------- The page verdict line (figure documents and view-only PDFs, page: true)
// The pin body a page verdict saves from the whole page's pick answer (D7): on a figure document the rung whose element
// is the page's figure (el.path == [el.id]) - its lines and element - else a region answer whose element is that
// figure, else
// - the pick chose an element inside the figure: one covering 40% of the page wins a whole-page drag (pick_element) - a
// region over the whole page naming the figure, the root of that element's path, as the composer's verdict saves it
// (figureVerdictBody, ADR-0022 D2); on a view-only PDF the region answer as it is. null when a figure page's answer
// names no element (its map could not be read). Pure but for the figure helpers.
function pageVerdictBody(answer: PickAnswer, kind: string | undefined): Record<string, unknown> | null {
  const root = (element: PinElement | undefined) =>
    !!element && Array.isArray(element.path) && element.path.length === 1 && element.path[0] === element.id;
  if (isFigureKind(kind)) {
    const rung = isRegion(answer) ? null : (answer.levels || []).find((candidate: Rung) => root(candidate.el));
    if (rung)
      return figureFields(
        {
          file: answer.file,
          name: answer.name,
          page: answer.page,
          lo: rung.lo,
          hi: rung.hi,
          raw_lo: answer.raw_lo,
          raw_hi: answer.raw_hi,
          via: answer.via,
          score: answer.score,
          frac: answer.frac,
          quote: answer.quote,
          pdf_build: answer.pdf_build || undefined,
          src_mtime: answer.src_mtime,
          scope: rung.level,
        },
        rung.el,
        rung,
      );
    if (isRegion(answer) && root(answer.el))
      return figureFields(
        { page: answer.page, frac: answer.frac, quote: answer.quote, pdf_build: answer.pdf_build || undefined },
        answer.el,
        null,
      );
    const figure = answer.el && Array.isArray(answer.el.path) ? answer.el.path[0] : null;
    if (typeof figure === 'string' && figure)
      return figureFields(
        { page: answer.page, frac: WHOLE_PAGE.slice(), quote: '', pdf_build: answer.pdf_build || undefined },
        { id: figure, path: [figure], frac: WHOLE_PAGE.slice() },
        null,
      );
    return null;
  }
  return isRegion(answer)
    ? { page: answer.page, frac: answer.frac, quote: answer.quote, pdf_build: answer.pdf_build || undefined }
    : null;
}

// What a press on page `page` of the document on screen saves against: its document, kind, build and page size and its
// target's name, with the visit it was made in. A save runs on these - not on the document on screen when it runs - so
// a press made before switching documents is saved, and one queued meanwhile is too (pressPageVerdict,
// savePageVerdict). null when the page is not there.
/** Capture the signed-in person and page at press time so later visits cannot inherit that press's key. */
function pageSaveContext(page: number): {
  doc: string | null;
  login: string;
  kind: string | undefined;
  build: string;
  w: number;
  h: number;
  target: string;
  visit: Visit;
} | null {
  const facts = META && META.pages[page - 1];
  if (!META || !facts) return null;
  return {
    doc: DOC,
    login: META.me.login,
    kind: META.kind,
    build: META.pages_build || '',
    w: facts.pt_w,
    h: facts.pt_h,
    target: pageTargetShort(page),
    visit: captureVisit(),
  };
}

/** Verify the first save and the verdict the press would replace. On an empty line the latter must be in Trash. */
interface QueuedChoice {
  readonly savedId: number;
  readonly hasServerList: boolean;
  readonly targetId: number;
  readonly empty?: boolean;
}

// Saves word key as a verdict about page `page`'s whole target: a pick of the whole page on the build it was pressed
// on, the body pageVerdictBody makes of it, with no note, saved as a fix request for the agent. The composer's
// selection and draft stay as they are. The word becomes the page's current verdict - a new pin (the agent runs the
// newest, D4 and D5); pressing the current word takes it back instead (pressPageVerdict). It runs on its press's
// context (pageSaveContext): leaving the document while it runs does not drop it - it completes, and its undo is
// offered on the status line. Saved: '#42 저장됨 [되돌리기]' on the line for NOTICE_MS. An answer lost on the network -
// or a 5xx, which a server may send after writing - is checked by its key before anything is said; an answer that does
// not come within the wait of the composer's same request (API_WAIT.PICK, API_WAIT.SAVE) is lost. A refusal or a
// failure is said on the status line, result first ('판정 저장 실패 · <까닭> — <대상>'), and under the pressed line.
// While it is out the line says what it saves ('보류 저장 중…') and presses wait in NEXT_PRESS; the last of them is
// applied after it - also after a switch away and back, on the document it was pressed on - unless that word is the
// page's verdict by then. No save opens the reason popover: the line offers [이유 추가], and 'Enter 이유 쓰기' while
// the keys act on it.
/** Use server snapshots for replays and queued choices. Report an unverified choice separately from the first save. */
async function savePageVerdict(
  page: number,
  key: string,
  byKeyboard?: boolean,
  givenContext?: ReturnType<typeof pageSaveContext>,
  queuedRetry?: PageSaveKey,
  droppedAtPress: readonly Pin[] = serverPinsCurrent() ? DROPPED : [],
  supersede?: QueuedChoice,
) {
  const context = givenContext || pageSaveContext(page);
  if (!context) return;
  const slot = pageLineSlot(page, context.doc);
  if (SAVING_LINES.has(slot)) return;
  const visit = context.visit,
    sameLogin = () => META?.me.login === context.login,
    here = () => sameLogin() && DOC === context.doc,
    sameScope = () => currentVisit(visit) && sameLogin() && context.build === (META?.pages_build || '');
  const fail = (text: string, notice: Notice | null) => {
    if (here())
      LINE_SAVE_ERROR.set(page, { text, doc: context.doc, build: context.build, notices: notice ? [notice] : [] });
  };
  // Said on the status line with what it was for, result first, and under the pressed line.
  const failed = (why: string) => {
    const notice = lineNote(
      translateTemplate('판정 저장 실패 · {why} — {target}', { why, target: context.target }),
      NOTICE_KIND.ERR,
      null,
      {
        source: 'page-verdict',
        literal: true,
      },
    );
    fail(translateTemplate('{what} 실패', { what: translate('판정 저장') }) + ' — ' + why, notice);
  };
  const samePress = (next: PagePress) =>
    next.key === key && next.visit.seq === visit.seq && next.login === context.login && next.build === context.build;
  // A restore advances the revision. A later withdrawal under the same id is a different action.
  const sameWithdrawal = (dropped: Pin) =>
    droppedAtPress.some((pin) => pin.id === dropped.id && pin.rev === dropped.rev);
  /** A press on a changed server line replaces the pending choice and gets its own pick and final check. */
  const replacement = (next: PagePress | undefined): QueuedChoice | undefined => {
    if (!supersede || !next || !samePress(next) || next.visibleId === null) return;
    if (next.visibleId === (supersede.empty ? 0 : supersede.targetId)) return;
    // The write was acknowledged even if its refresh failed. This press saw a later server list.
    return {
      savedId: supersede.savedId,
      hasServerList: true,
      targetId: next.visibleId || supersede.targetId,
      empty: !next.visibleId,
    };
  };
  /** Reject an inconclusive read visibly. A split live and Trash read cannot confirm either verdict. */
  const canSupersede = ({ savedId, hasServerList, targetId, empty }: QueuedChoice, applied = true) => {
    if (!sameScope() || replacement(NEXT_PRESS.get(slot))) return false;
    if (!hasServerList || !applied || !serverPinsCurrent() || !composerQueue().keyed()) {
      failed(translate('서버에 닿지 않습니다'));
      return false;
    }
    for (const id of [savedId, targetId]) {
      const dropped = DROPPED.find((pin) => pin.id === id),
        live = findAnyPin(id);
      if (dropped && !live && (id === savedId || empty) && sameWithdrawal(dropped)) continue;
      if (dropped || !live) {
        failed(
          dropped ? translateTemplate('핀 #{id} 삭제됨', { id }) : translateTemplate('핀 #{id} 이 없습니다', { id }),
        );
        return false;
      }
    }
    const current = currentVerdictOn(context.doc, page);
    if ((current?.id ?? 0) !== (empty ? 0 : targetId) || verdictOf(current) === key) {
      failed(translateTemplate('{name}{p} 바뀌었습니다', { name: translate('판정'), p: '이' }));
      return false;
    }
    return true;
  };
  let saved = false,
    hasServerList = false,
    got = 0,
    listed = 0; // the verdict the list shows for a save whose answer was lost (showsSavedVerdict)
  if (here()) LINE_SAVE_ERROR.delete(page);
  // A key save (a digit, Enter or Space on a word) hands the focus to the line's way to the reason ('Enter 이유 쓰기'),
  // so Enter there opens it - on the pressed word Enter would take the verdict back - unless the person put the focus
  // anywhere else meanwhile (another page's word, a '#N' link, the panel): a redraw that puts it back on the same
  // word's button is no move.
  let away = false;
  const moved = (event: FocusEvent) => {
    const target = event.target;
    if (!(
      target instanceof HTMLElement &&
      target.dataset.act === 'pv-save' &&
      target.dataset.key === key &&
      target.dataset.page === String(page)
    ))
      away = true;
  };
  document.addEventListener('focusin', moved);
  const before = currentVerdictOn(context.doc, page),
    previousId = before ? before.id : 0, // the verdict a save replaces: a draft kept for it moves on
    openBefore = REASON_SESSION; // the reason popover this press moves on from, when it is another page's
  // What has the focus on this line may step out of it while the save is out: a take-back's [되돌리기] goes with its offer
  // (below), and a floating stacked line holds its way to the reason back beside the save's words (components.css). The
  // line would then put the focus on another of its controls, as if the person had moved it, and the save would not hand
  // it to the reason after: it goes to the word being saved first.
  const focused = focusedElement();
  if (here() && focused?.closest('#doc .pv[data-page="' + page + '"]') && !focused.closest('.vd-btns,.pv-pop'))
    lineWord(page, key)?.focus({ preventScroll: true });
  // A new verdict on the line ends the line's offer of a take-back's [되돌리기] (the status line keeps its own): the
  // line is about the new verdict, and while the offer lasts its [이유 추가] steps out (components.css), so the focus a
  // key save hands it would go nowhere.
  LINE_UNDO_OFFERS.delete(slot);
  SAVING_LINES.set(slot, key);
  drawPageVerdicts();
  // Bind the retry before picking. A list read during the pick may show this very verdict and retire its key.
  const pending = currentVisit(visit) ? PAGE_SAVE_KEYS.get(page) : undefined,
    retry = queuedRetry ?? (pending?.key === key ? pending : undefined);
  let attempt = retry;
  if (pending && !retry) PAGE_SAVE_KEYS.delete(page);
  /** A queued repeat can outlive the list entry for its write. Keep its original baseline across retries. */
  const rememberKey = () => {
    if (attempt && sameScope()) PAGE_SAVE_KEYS.set(page, attempt);
  };
  if (queuedRetry) rememberKey();
  try {
    if (supersede?.hasServerList && !canSupersede(supersede)) return;
    const answer = (
      await api('POST /api/pick', {
        body: {
          page,
          x0: 0,
          y0: 0,
          x1: context.w,
          y1: context.h,
          frac: WHOLE_PAGE.slice(),
          pdf_build: context.build || undefined,
          doc: context.doc || undefined,
        },
        what: '판정 저장',
        silent: true,
        wait: API_WAIT.PICK,
      })
    ).data;
    if (!sameLogin()) return;
    if (isRefusal(answer)) {
      failed(errText(answer));
      if (answer.pdf_build_gone && here()) refreshDoc().catch(() => {});
      return;
    }
    const body = pageVerdictBody(answer, context.kind);
    if (!body) {
      const notice = lineNote(
        '이 그림은 쪽 판정을 받지 못합니다 — 그림 위를 끌어 고른 뒤 판정합니다',
        NOTICE_KIND.WARN,
        null,
        { source: 'page-verdict' },
      );
      fail(translate('이 그림은 쪽 판정을 받지 못합니다 — 그림 위를 끌어 고른 뒤 판정합니다'), notice);
      return;
    }
    Object.assign(body, {
      note: '',
      doc: context.doc || undefined,
      kind_req: REQUEST_KIND.FIX,
      assignee: ASSIGNEE_AGENT,
      verdict: key,
    });
    /** A refusal rules out this attempt only. Only a confirmed, previously visible deletion permits one fresh key. */
    const write = async (reuse?: PageSaveKey, replacedId = 0): Promise<PinSaved | null> => {
      if (reuse && !composerQueue().keyed()) return null;
      const idem = composerQueue().keyed() ? reuse?.idem || composerQueue().key() : undefined;
      if (!reuse && idem) {
        // Picking or verifying a replay may have changed the line. A restore of any known verdict is still older.
        attempt = {
          visit,
          login: context.login,
          build: context.build,
          previousId: Math.max(previousId, replacedId, currentVerdictOn(context.doc, page)?.id ?? 0),
          key,
          idem,
        };
        rememberKey();
      }
      let data: PinSaved;
      try {
        const sent = await api('POST /api/pin', {
          body: { ...body, idem },
          what: '판정 저장',
          silent: true,
        });
        if (!savedPin(sent.data)) throw new Error('POST /api/pin answered no pin');
        data = sent.data;
      } catch (error) {
        if (!sameLogin()) return null;
        if (isApiError(error) && error.status && error.status < 500) {
          if (!reuse) {
            if (currentVisit(visit)) PAGE_SAVE_KEYS.delete(page);
            attempt = undefined;
          }
          throw error;
        }
        const result = idem && composerQueue().keyed() ? await lookupPinSave(idem, context.doc, API_WAIT.READ) : null;
        if (!result || isRefusal(result)) throw error;
        data = result;
      }
      if (!sameLogin()) return null;
      if (!data.replay) return data;
      // Both the retry and the lookup can name a deleted pin. Only the latest applied server answers count.
      const loaded = (await loadServerPins()) && serverPinsCurrent();
      if (!sameLogin()) return null;
      const { id } = data,
        dropped = DROPPED.find((pin) => pin.id === id),
        live = findAnyPin(id);
      if (loaded && live && !dropped) return data;
      if (loaded && !live && dropped && reuse && composerQueue().keyed() && sameWithdrawal(dropped))
        return write(undefined, id);
      rememberKey();
      failed(
        !loaded
          ? translate('서버에 닿지 않습니다')
          : dropped
            ? translateTemplate('핀 #{id} 삭제됨', { id })
            : translateTemplate('핀 #{id} 이 없습니다', { id }),
      );
      return null;
    };
    // The pick can outlast either verdict. Keep the old key for any further repeats until the new write actually starts.
    if (supersede && (!canSupersede(supersede) || !canSupersede(supersede, await loadServerPins()))) return;
    const result = await write(supersede ? undefined : retry, supersede?.targetId);
    if (!result || !sameLogin()) return;
    const { id } = result;
    saved = true;
    got = id;
    SAVED_LINES.set(slot, id);
    sourceOk('page-verdict');
    if (SECTION_SEEN.open) SECTION_SEEN.open.add(id); // my own new pin is never 'new' on a collapsed header
    const chip = undoNote(
      NOTICE_PLACE.CHIP,
      translateTemplate('#{id} {word} 판정 저장됨 · {target} — 되돌리면 판정을 거둡니다', {
        id,
        word: verdictLabel(key, context.doc),
        target: context.target,
      }),
      { label: '되돌리기', wait: true, fn: verdictUndo(id) },
      {
        pin: id,
        pending: true,
        label: translateTemplate('#{id} 저장됨 · {word}', { id, word: verdictLabel(key, context.doc) }),
      },
    );
    // the reason popover: a draft on this line moves to the new verdict
    if (here()) followSaveWithReason(page, id, key, !!byKeyboard, previousId, openBefore);
    hasServerList = !!result.replay || (await loadServerPins());
    settleChip(chip);
    if (here()) showPressedHint(page);
  } catch (error) {
    const x = isApiError(error) ? error : null,
      unanswered = !x || !x.status || x.status >= 500;
    // The list may have shown the verdict while the answer was still waited for: nothing failed.
    const current = currentVerdictOn(context.doc, page);
    if (!saved && unanswered && sameLogin() && attempt && current && showsSavedVerdict(attempt, current))
      listed = current.id;
    if (!saved && !listed && sameLogin())
      failed(x && x.status ? errText(x.data) || 'HTTP ' + x.status : translate('서버에 닿지 않습니다'));
  } finally {
    document.removeEventListener('focusin', moved);
    SAVING_LINES.delete(slot);
    SAVED_LINES.delete(slot);
    KEY_SAVE_OUT.delete(slot);
    const verdictId = saved ? got : listed;
    if (verdictId) JUST_SAVED.set(slot, { key, until: Date.now() + CANCEL_HOLD_MS });
    // A popover opened by Enter while this save was out: bound to it now if its Enter came after the number was known
    // (the list still being read), else, the save failed, its text kept as the page's draft. A verdict that only the
    // list shows takes every reason of the line now, as an answer would have had it (above).
    const waitingPopover =
      here() &&
      REASON_SESSION &&
      !REASON_SESSION.id &&
      REASON_SESSION.page === page &&
      REASON_SESSION.doc === context.doc;
    if (verdictId && here() && (listed || waitingPopover))
      followSaveWithReason(page, verdictId, key, !!byKeyboard, previousId, openBefore);
    const kept = !verdictId && here() ? keepUnboundReason(page) : null;
    // one moved away from meanwhile: written on this verdict wherever the person is now
    const left = settleDetachedReason(slot, verdictId, key);
    // What they said of the failure goes with it (endSaveError).
    if (here()) for (const notice of [kept, left]) if (notice) LINE_SAVE_ERROR.get(page)?.notices.push(notice);
    drawPageVerdicts();
    if (sameLogin() && currentVisit(visit) && byKeyboard && !away) {
      const reasonOpen = findMaybe(
        document,
        '#doc .pv[data-page="' + page + '"] [data-act="pv-reason-open"]',
        HTMLElement,
      );
      if (!reasonOpen || !verdictId) refocusLineWord(page, key);
      else if (!focusLine(page)) searchToPage(); // the line holds it back: Enter opens the reason from the pages too
      // never left on nothing: the line's own control
      if (verdictId && document.activeElement === document.body && !focusLine(page)) searchToPage();
      // The focus the save moved there raises no description box: the press's own description of the pressed word
      // stands over the words for a few seconds (showPressedHint), and on a one-row line the two boxes would overlap. A
      // focus the person moves raises it.
      if (verdictId) hideTip();
    }
    const next = NEXT_PRESS.get(slot);
    NEXT_PRESS.delete(slot);
    if (next && next.login === context.login && sameLogin()) {
      const cur = currentVerdictOn(context.doc, page); // the last press made meanwhile, on the document it was made on
      if (!(cur && verdictOf(cur) === next.key)) {
        // The last write may have replaced a replay. Carry its key even if the refreshed line retired it.
        const repeat = samePress(next),
          unwrittenChoice = supersede && (!attempt || attempt === queuedRetry);
        // Before dispatch or after a refusal, repeats share the choice's result. Only a changed, verified line
        // justifies a new choice. An ambiguous response keeps its own key for replay.
        const choice = unwrittenChoice
          ? replacement(next)
          : repeat && attempt && saved && next.visibleId !== null && next.visibleId > got
            ? { savedId: got, hasServerList, targetId: next.visibleId }
            : undefined;
        if (!repeat || ((!unwrittenChoice || choice) && composerQueue().keyed() && (attempt || !saved))) {
          const fresh = here() && !repeat ? pageSaveContext(page) : null;
          if (next.how === 'key') KEY_SAVE_OUT.add(slot);
          savePageVerdict(
            page,
            next.key,
            !!next.how,
            fresh || context,
            repeat ? attempt : undefined,
            next.dropped,
            choice,
          );
        }
      }
    }
    settleFailedCancelDraft(slot);
  }
} // a failed take-back's draft that waited for this save (a next save started just now waits on)

// Word key's button on page `page`'s line while it takes a press, else null.
function lineWord(page: number, key: string): HTMLButtonElement | null {
  const button = findMaybe(
    document,
    '#doc .pv[data-page="' + page + '"] [data-act="pv-save"][data-key="' + CSS.escape(key) + '"]',
    HTMLButtonElement,
  );
  return button && !button.disabled && button.getAttribute('aria-disabled') !== 'true' ? button : null;
}

// Gives the focus back to word key's button on page `page`'s line after its save: the pressed button was disabled and
// redrawn while the request ran, which dropped the focus. Not when the person put the focus somewhere else meanwhile
// (savePageVerdict watches for that) or it is on something now.
function refocusLineWord(page: number, key: string) {
  const active = document.activeElement;
  if (active && active !== document.body && document.contains(active)) return;
  lineWord(page, key)?.focus({ preventScroll: true });
}

// A press made a word page `page`'s verdict, or found it another's or handled and left it: its line shows the pressed
// word's context for PRESSED_HINT_MS.
const PRESSED_HINT_MS = 4000;

function showPressedHint(page: number) {
  const line = findMaybe(document, '#doc .pv[data-page="' + page + '"]', HTMLElement);
  if (!line) return;
  line.classList.add('pv-onshow');
  clearTimeout(line._onT);
  line._onT = setTimeout(() => line.classList.remove('pv-onshow'), PRESSED_HINT_MS);
}

export { verdictPress };
