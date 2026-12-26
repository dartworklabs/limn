// [완료] on an open card. Done (or sent to review, for a screen without identity): a row in the card's place with
// [되돌리기] (reopenPin) for NOTICE_MS - other presses never end it (docs/handbook/viewer.md §알림 자리). A refusal: a
// banner on top of the panel.
import {
  DOC,
  DONE_ALL,
  DROPPED,
  META,
  OPEN_ALL,
  PINS,
  REVIEW_ALL,
  setOpenAll,
  setPins,
  setReviewAll,
  EDITOR,
  setEditorCurrent,
  findAnyPin,
} from '../app/state.ts';
import { restoreDroppedPin } from './flow-restore.ts';
import { claimActive } from './view-card-parts.ts';
import { reloadAfterWrite } from './flow-unanswered.ts';
import { translateTemplate, translate, TIP_TEXT } from '../platform/i18n.ts';
import { API_WAIT, api, isRefusal, leavesUnsure } from '../platform/api.ts';
import {
  NOTICE_ACT_WAIT,
  NOTICE_LATE_SRC,
  bannerNote,
  deferred,
  deferredNote,
  drawnBefore,
  endNotice,
  lineNote,
  quietNote,
  sourceEntry,
  sourceOk,
  undoNote,
} from '../platform/notices.ts';
import { showChange } from '../revisions/flow.ts';
import { drawStatus } from '../documents/view-status.ts';
import { drawTrash } from './view-cards.ts';
import { drawPins, loadPins, loadPinsNow, marks } from './flow-list.ts';
import { NOTICE_HOST, NOTICE_KIND, NOTICE_PLACE } from '../platform/tables.ts';
import { $, findMaybe, searchToPage } from '../platform/dom.ts';
import { PIN_STATE } from '../app/rules-tables.ts';
import { confirmFields, pinState, reviewClose, sameReviewClose, type ReviewClose } from '../app/rules-pins.ts';
import { pdoc } from '../documents/state.ts';
import { CONFIRMING, CONFIRMING_PIN, DELETING, PURGING, markMine } from './state.ts';
import { sendWaitingReplies } from './state-unsent.ts';
/** The card revision and actor of the first press, shared by all its retries. */
interface CloseAttempt {
  readonly baseRev: number;
  readonly login: string | undefined;
  /** The revisions [되돌리기] was offered for: the list may show the close while a retry of it is answered too. */
  readonly offered: Set<number>;
}
/** Keep the revision an undo may target. A no-op 200 can also report another writer's close. */
function closeRevision(id: number, pin: Pin | null, attempt: CloseAttempt): number | undefined {
  if (pin?.id !== id || pin.rev !== attempt.baseRev + 1 || pinState(pin) === PIN_STATE.OPEN) return undefined;
  const by = pin.closed_by?.login;
  return !by || !attempt.login || by === attempt.login ? pin.rev : undefined;
}
/** Report a stale close or undo only once the replacement list has actually arrived. */
async function closeConflict() {
  if (await loadPinsNow())
    bannerNote(NOTICE_HOST.LIST, '다른 쪽이 이 핀을 먼저 바꿨습니다 — 최신 값을 불러왔습니다', NOTICE_KIND.WARN);
}
/**
 * Close a pin on the revision its card showed. A reply this person wrote to it just before goes first: after the close
 * it would open the pin again. A retry keeps the original card revision even if a reload already shows a reopened or
 * newly claimed pin.
 */
async function closePin(id: number, original?: CloseAttempt) {
  const cardBefore = drawnBefore($('#pins'), '.pin.card', id),
    record = OPEN_ALL.find((pin) => pin.id === id) || null;
  if (!record && !original) {
    await loadPins();
    return;
  }
  const first = original || { baseRev: record?.rev ?? 0, login: META?.me?.login, offered: new Set<number>() },
    attempt = { ...first, baseRev: await sendWaitingReplies(id, first.baseRev) };
  let failure: unknown = null;
  /** Say once that the pin is closed, on `revision`, with the undo that opens that revision again. */
  const said = (state: string | null, revision: number) => {
    if (attempt.offered.has(revision)) return;
    attempt.offered.add(revision);
    markMine(id);
    undoNote(
      NOTICE_PLACE.ROW,
      translateTemplate(
        state === PIN_STATE.REVIEW
          ? '핀 #{id} 검토 대기로 보냄 — 이 화면에 신원이 없어(로컬) 에이전트가 닫은 것으로 칩니다'
          : '핀 #{id} 완료',
        { id },
      ),
      { label: '되돌리기', wait: true, fn: () => reopenPin(id, revision) },
      { pin: id, sec: 'open', prev: cardBefore, rec: record },
    );
  };
  try {
    const { status, data } = await api('POST /api/pins/{id}/close', {
      id,
      body: { base_rev: attempt.baseRev },
      what: '완료',
      where: NOTICE_HOST.LIST,
      expect: [409],
      retry: () => closePin(id, attempt),
    });
    if (status === 409 || isRefusal(data)) return closeConflict();
    if (!data.ok) {
      bannerNote(NOTICE_HOST.LIST, translateTemplate('완료 실패 — 핀 #{id} 이 없습니다', { id }), NOTICE_KIND.ERR);
    } else {
      const revision = closeRevision(id, data.pin, attempt);
      if (revision === undefined) return closeConflict();
      said(data.state, revision);
    }
  } catch (error) {
    failure = error;
  }
  const closed = () => closeRevision(id, findAnyPin(id), attempt),
    done = await reloadAfterWrite(id, 'close', failure, loadPins, () => closed() !== undefined),
    now = findAnyPin(id),
    revision = closed();
  if (done && now && revision !== undefined) said(pinState(now), revision);
}
// The warning for a confirm answered 409 'conflict', chosen by the pin that 409 carries: still awaiting review means it
// was closed again - look at the new result, then confirm; any other state (a person closed it straight to done) has
// nothing to confirm. A body without the pin (an older server) keeps the closed-again warning.
function confirmConflictText(id: number, pin: Pin | null | undefined) {
  return pin && pinState(pin) !== PIN_STATE.REVIEW
    ? translateTemplate('핀 #{id} 은 이미 완료로 닫혔습니다 — 확인할 것이 없습니다', { id })
    : translateTemplate('핀 #{id} 은 다시 닫혔습니다 — 새 결과를 보고 확인하세요', { id });
}
// What kind of banner that 409 conflict is, by the same rule as its text: closed again is a WARN that still asks for a
// look ([변경 보기]); already done by a person is INFO with nothing to do. Pure.
function confirmConflictKind(pin: Pin | null | undefined): string {
  return pin && pinState(pin) !== PIN_STATE.REVIEW ? NOTICE_KIND.INFO : NOTICE_KIND.WARN;
}
// Says a confirm answered 409 'conflict' in a banner on top of the review section (confirmConflictText,
// confirmConflictKind).
function confirmConflict(id: number, pin: Pin | null | undefined) {
  const kind = confirmConflictKind(pin);
  bannerNote(
    NOTICE_HOST.REVIEW,
    confirmConflictText(id, pin),
    kind,
    kind === NOTICE_KIND.WARN ? { label: '변경 보기', tip: TIP_TEXT.change, fn: () => showChange(id) } : null,
  );
}
// Awaiting review -> done; the person who confirmed (confirmed_by) is recorded. The card's [확인] and the changes
// view's guide line call this one function. Like a reply it is a deferred send: the card leaves the review section at
// once (CONFIRMING, pins/state.ts, keeps it out of every pin snapshot meanwhile, derivePinLists), a row in its place offers [되돌리기]
// for NOTICE_MS and the request goes when that row does; the undo puts the card back with nothing sent. The request
// names the close the card showed (done_at and close_id), so a pin reopened and closed again answers 409 'conflict'
// instead of confirming a result nobody looked at; a 409 'open' means it was reopened and is still open
// (docs/handbook/api.md §검토 대기). Both are banners on top of the review section (confirmConflict).
/** Confirm only the close shown in the guide or on the card, checking again after the undo window. */
function confirmPin(id: number, guide?: ReviewClose, anchor?: DOMRect) {
  if (CONFIRMING.has(id)) return;
  const at = REVIEW_ALL.findIndex((listed) => listed.id === id),
    pin = at < 0 ? null : REVIEW_ALL[at];
  if (!pin) return;
  const shown = guide || reviewClose(pin);
  const body = confirmFields(shown);
  if (!body) {
    bannerNote(
      NOTICE_HOST.REVIEW,
      translateTemplate('핀 #{id} 확인 실패 — 닫기 기록을 식별할 수 없습니다', { id }),
      NOTICE_KIND.WARN,
    );
    return;
  }
  if (!sameReviewClose(shown, pin)) {
    confirmConflict(id, pin);
    return;
  }
  const cardBefore = drawnBefore($('#review-pins'), '.pin.card', id);
  CONFIRMING.add(id);
  CONFIRMING_PIN.set(id, pin);
  setReviewAll(REVIEW_ALL.filter((listed) => listed.id !== id));
  drawPins();
  marks();
  const pendingConfirm = deferred(
    async (leaving) => {
      let failure: unknown = null;
      try {
        // A reply written before the confirm goes first. A page that is being left has already sent it, and cannot wait.
        if (!leaving) await sendWaitingReplies(id, 0);
        const fresh = CONFIRMING_PIN.get(id);
        if (fresh && !sameReviewClose(shown, fresh)) {
          confirmConflict(id, fresh);
          return;
        }
        const { data } = await api('POST /api/pins/{id}/confirm', {
          id,
          what: '확인',
          where: NOTICE_HOST.REVIEW,
          expect: [409],
          keepalive: true,
          body,
        });
        if (isRefusal(data) && data.error === PIN_STATE.OPEN)
          bannerNote(
            NOTICE_HOST.REVIEW,
            translateTemplate('핀 #{id} 은 이미 다시 열렸습니다', { id }),
            NOTICE_KIND.WARN,
          );
        else if (isRefusal(data) && data.error === 'conflict') confirmConflict(id, data.pin);
        else if (isRefusal(data) || !data.ok)
          bannerNote(
            NOTICE_HOST.REVIEW,
            translateTemplate('확인 실패 — 핀 #{id} 이 없습니다', { id }),
            NOTICE_KIND.ERR,
          );
        else markMine(id);
      } catch (error) {
        failure = error;
      } finally {
        CONFIRMING.delete(id);
        CONFIRMING_PIN.delete(id);
        await reloadAfterWrite(id, 'confirm', failure, loadPins, () => {
          const now = findAnyPin(id);
          return !!now && pinState(now) === PIN_STATE.DONE;
        });
      }
    },
    // The undo puts the pin back as the latest list has it (CONFIRMING_PIN, which applyPinLists keeps or drops): still
    // awaiting review, it goes back where it was; gone from that list it is not brought back - the order stays as the
    // server has it - and a pin deleted elsewhere is said so (a reopened or confirmed one is on its own list already).
    () => {
      const now = CONFIRMING_PIN.get(id);
      CONFIRMING.delete(id);
      CONFIRMING_PIN.delete(id);
      if (now && !REVIEW_ALL.some((listed) => listed.id === id)) {
        const index = Math.min(at, REVIEW_ALL.length);
        setReviewAll([...REVIEW_ALL.slice(0, index), now, ...REVIEW_ALL.slice(index)]);
      } else if (!now && ![OPEN_ALL, REVIEW_ALL, DONE_ALL].some((list) => list.some((listed) => listed.id === id)))
        lineNote(translateTemplate('핀 #{id} 은 그사이 다른 곳에서 지워졌습니다', { id }), NOTICE_KIND.WARN);
      drawPins();
      marks();
    },
  );
  const note = deferredNote(
    pendingConfirm,
    anchor ? NOTICE_PLACE.CHIP : NOTICE_PLACE.ROW,
    translateTemplate('핀 #{id} 확인 · 완료로 옮겼습니다', { id }),
    {
      pin: id,
      sec: 'review',
      prev: cardBefore,
      rec: pin,
      anchor,
    },
  );
  if (anchor && note.el) findMaybe(note.el, '.nt-act', HTMLButtonElement)?.focus({ preventScroll: true });
}
/** Preflight the row's close for older servers and bind the write to that same revision in case the pin changes. */
async function reopenPin(id: number, revision: number): Promise<boolean> {
  let ok = false,
    sent = false,
    failure: unknown = null;
  const said = () => quietNote(translateTemplate('핀 #{id} 완료를 되돌렸습니다', { id }));
  try {
    const { data } = await api('GET /api/pins/{id}', {
      id,
      what: '핀 읽기',
      where: NOTICE_HOST.LIST,
      wait: API_WAIT.READ,
    });
    const current = data?.pin;
    if (
      current?.id !== id ||
      current.rev !== revision ||
      pinState(current) === PIN_STATE.OPEN ||
      (findAnyPin(id)?.rev ?? 0) > revision
    ) {
      await closeConflict();
      return false;
    }
    sent = true;
    const { status, data: reopened } = await api('POST /api/pins/{id}/reopen', {
      id,
      body: { base_rev: revision },
      what: '다시 열기',
      where: NOTICE_HOST.LIST,
      expect: [409],
    });
    if (
      status === 409 ||
      isRefusal(reopened) ||
      !reopened?.ok ||
      reopened.pin?.id !== id ||
      pinState(reopened.pin) !== PIN_STATE.OPEN
    ) {
      await closeConflict();
      return false;
    }
    ok = true;
    markMine(id);
    said();
  } catch (error) {
    if (sent) failure = error;
  }
  const done = await reloadAfterWrite(id, 'reopen', failure, loadPins, () => {
    const now = findAnyPin(id);
    return !!now && now.rev === revision + 1 && pinState(now) === PIN_STATE.OPEN;
  });
  if (done) said();
  return ok || done;
}
// [삭제] (a verdict pin's card: [지우기]) takes the pin off the list at once (no confirmation) and leaves a row in its
// place with [되돌리기] for NOTICE_MS; it waits in the Trash. A failure puts the card back. undoSave = the save chip's
// [되돌리기]: silent, as the composer comes back with the selection - and again = what that failure's [다시 시도] runs
// (the whole undo, so the composer comes back too). options.say: the caller says the drop and offers its undo where it
// was pressed (a page line's [판정 취소], verdict/flow-line.ts cancelLineVerdict), options.where is where a failure is
// said and options.what what it names. Resolves with whether the pin was deleted.
async function dropPin(
  id: number | null,
  undoSave: boolean,
  again?: () => unknown,
  options?: { say?: () => void; where?: string; what?: string },
): Promise<boolean> {
  const was = OPEN_ALL,
    cardBefore = drawnBefore($('#pins'), '.pin.card', id),
    record = was.find((pin) => pin.id === id) || null;
  let ok = false,
    lost = false;
  if (id !== null) DELETING.set(id, record);
  setOpenAll(OPEN_ALL.filter((pin) => pin.id !== id));
  setPins(PINS.filter((pin) => pin.id !== id));
  if (EDITOR.current && EDITOR.current.id === id) setEditorCurrent(null);
  drawPins();
  marks();
  // this person's own drop: the next list never says someone else deleted it, also when the answer is lost
  markMine(id);
  const source = 'POST /api/pins/' + id + '/drop';
  try {
    await api('POST /api/pins/{id}/drop', {
      id,
      what: (options && options.what) || '삭제',
      where: (options && options.where) || NOTICE_HOST.LIST,
      retry:
        again ||
        (() => {
          dropPin(id, undoSave, undefined, options);
        }),
    });
    ok = true;
    if (id !== null) DELETING.set(id, null); // deleted: only a list applied from here on can bring it back
  } catch (error) {
    lost = leavesUnsure(error);
    // It goes back to its place as the newest list has it. One that a list has closed or deleted stays off.
    const latest = id !== null && DELETING.get(id);
    if (id !== null) DELETING.delete(id);
    if (record && latest && pinState(latest) === PIN_STATE.OPEN) {
      const next = was.slice(was.indexOf(record) + 1).find((pin) => OPEN_ALL.some((listed) => listed.id === pin.id));
      const at = next ? OPEN_ALL.findIndex((pin) => pin.id === next.id) : OPEN_ALL.length;
      setOpenAll([...OPEN_ALL.slice(0, at), latest, ...OPEN_ALL.slice(at)]);
      setPins(OPEN_ALL.filter((pin) => pdoc(pin) === DOC));
      drawPins();
      marks();
    }
  }
  await loadPins();
  const relisted = id !== null && !!DELETING.get(id);
  if (id !== null) DELETING.delete(id); // a list asked for before the answer may have come until now
  // A list still had it although it was deleted: somebody restored it since, or that list was an old one.
  if (ok && relisted) await loadPins();
  // An answer lost on the way back, or a server failure: the list says whether the pin went. If it did the drop is done - its failure and
  // its [다시 시도] (which would find nothing to drop) go, and it is said as done.
  if (!ok && lost && !findAnyPin(id) && DROPPED.some((dropped) => dropped.id === id)) {
    ok = true;
    sourceOk(source);
  }
  if (ok && !(relisted && findAnyPin(id))) {
    markMine(id);
    if (undoSave) quietNote(translateTemplate('핀 #{id} 저장을 되돌렸습니다', { id }));
    else if (options && options.say) options.say();
    else
      undoNote(
        NOTICE_PLACE.ROW,
        translateTemplate('핀 #{id} 삭제됨 · 휴지통에 30일 보관', { id }),
        { label: '되돌리기', wait: true, fn: () => restorePin(id) },
        { pin: id, sec: 'open', prev: cardBefore, rec: record },
      );
  }
  return ok;
}
// [영구 삭제] (owner): the row leaves the Trash at once (PURGING, pins/state.ts) and a row in its place offers
// [되돌리기]; the request goes out when that row does (deferred, NOTICE_MS).
function purgePin(id: number) {
  const cardBefore = drawnBefore($('#trash-list'), '.arc-row', id);
  PURGING.add(id);
  drawTrash();
  drawPins();
  const pendingPurge = deferred(
    async () => {
      let failure: unknown = null;
      try {
        await api('POST /api/pins/{id}/purge', {
          id,
          what: '영구 삭제',
          where: NOTICE_HOST.TRASH,
          keepalive: true,
        });
      } catch (error) {
        failure = error;
      }
      PURGING.delete(id);
      await reloadAfterWrite(id, 'purge', failure, loadPins, () => !DROPPED.some((dropped) => dropped.id === id));
    },
    () => {
      PURGING.delete(id);
      drawTrash();
      drawPins();
    },
  );
  deferredNote(pendingPurge, NOTICE_PLACE.TRASH, translateTemplate('핀 #{id} 영구 삭제', { id }), {
    pin: id,
    prev: cardBefore,
  });
}
function restorePin(id: number | null, settled?: () => void) {
  return restoreDroppedPin(id, loadPins, settled);
}
// [되살리기] on a Trash row: restorePin with the bound an undo's request has (noticeAct, NOTICE_ACT_WAIT). Past it
// without an answer '되살리기의 답이 늦습니다 · 핀 #N' is said where a failure of it would be (bannerNote: the Trash
// while it is open, else the list, else the status line - one title there, as noticeLate's), once per pin (its source).
// Closing the Trash takes it out to where it can be seen, as the Trash's undo rows go to the status line. It goes when
// the request is answered - not after the list reload, so a failure's banner, which takes its place, is never taken
// with it - and a focus on it (its [x]) goes to the row's [되살리기] (the reload then moves it on, trashRefocus), else
// into the Trash, else to the pages.
async function trashRestore(id: number | null) {
  const source = NOTICE_LATE_SRC + 'restore:' + id,
    trash = $('#trash');
  const say = () => {
    const text = translate('되살리기의 답이 늦습니다') + ' · ' + translateTemplate('핀 #{id}', { id });
    const message = bannerNote(NOTICE_HOST.LIST, text, NOTICE_KIND.WARN, null, { literal: true, source: source });
    if (message && message.place === NOTICE_PLACE.LINE) {
      message.title = text;
      message.desc = '';
      drawStatus();
    }
  };
  const out = () => {
    const notice = sourceEntry(source);
    if (notice && notice.place === NOTICE_PLACE.BANNER && notice.host === NOTICE_HOST.TRASH) {
      endNotice(notice, true);
      say();
    }
  };
  const wait = setTimeout(say, NOTICE_ACT_WAIT);
  trash.addEventListener('close', out);
  await restorePin(id, () => {
    clearTimeout(wait);
    trash.removeEventListener('close', out);
    const notice = sourceEntry(source),
      had = !!notice && !!notice.el && notice.el.contains(document.activeElement);
    sourceOk(source);
    if (!had) return;
    const trashList = $('#trash-list'),
      found = trash.open
        ? trashList.querySelector('.arc-row[data-id="' + id + '"] [data-act="restore"]') ||
          trashList.querySelector('[data-act="restore"]') ||
          trash.querySelector('[data-act="trash-close"]')
        : null,
      target = found instanceof HTMLElement ? found : null;
    if (target) target.focus();
    else searchToPage();
  });
}
// [풀기]: the in-progress mark goes. Silent - the badge goes with it.
async function unclaimPin(id: number | null) {
  let failure: unknown = null;
  const said = () => quietNote(translateTemplate('핀 #{id} 처리 중 표시를 풀었습니다', { id }));
  try {
    await api('POST /api/pins/{id}/unclaim', {
      id,
      what: '처리 중 풀기',
      where: NOTICE_HOST.LIST,
      retry: () => unclaimPin(id),
    });
    markMine(id);
    said();
  } catch (error) {
    failure = error;
  }
  const done = await reloadAfterWrite(id, 'unclaim', failure, loadPins, () => {
    const now = findAnyPin(id);
    return !!now && !claimActive(now);
  });
  if (done) said();
}
export { closePin, confirmPin, dropPin, purgePin, trashRestore, unclaimPin, restorePin };
