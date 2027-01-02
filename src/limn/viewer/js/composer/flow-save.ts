// Append a note to an existing pin; a late response must leave any newer selection on screen. Its undo is a chip on
// that pin's mark ('덧붙임 [되돌리기]', docs/handbook/viewer.md §알림 자리), and a failure a banner over the composer's
// save row. A focus the closed composer took goes to that pin's mark (focusPlace).
import {
  DOC,
  DONE_ALL,
  DROPPED,
  KIND_NEW,
  META,
  OPEN_ALL,
  PINS,
  REVIEW_ALL,
  captureVisit,
  findAnyPin,
  COMPOSE,
  setComposeBox,
  setComposeRetrySave,
  setComposeRetryVerdict,
  setComposeSaving,
  topPinId,
} from '../app/state.ts';
import { togglePendingSave, syncComposeSaveButtons } from './view-save.ts';
import { errText, translateTemplate, translate } from '../platform/i18n.ts';
import { SECTION_SEEN } from '../platform/prefs.ts';
import { API_WAIT, api, apiFailed, isApiError, isRefusal } from '../platform/api.ts';
import {
  bannerNote,
  endFailedSaves,
  focusRun,
  quietNote,
  settleChip,
  sourceOk,
  undoNote,
} from '../platform/notices.ts';
import { kindFor, wireScope } from './view-levels.ts';
import { figureRung, figureFields } from '../pdf/view-figure.ts';
import { renderSuggest, suggestForSave, suggestOff, suggestRebase } from './flow-suggest.ts';
import { SUGGEST_DRAFT, setSuggestCurrent } from './state-suggest.ts';
import {
  cancelSelection,
  composeFields,
  composeOwns,
  focusClosed,
  focusPlace,
  restoreSelection,
  selectionSnapshot,
} from './flow-selection.ts';
import { renderOverlapBanner } from './view-overlap.ts';
import {
  clearSavedDraft,
  isRestoredDraft,
  keepSentDraft,
  removeDraft,
  restoredDraftOwns,
  saveDraftSoon,
  savedDraftSnapshot,
  sentDraft,
  sentKey,
  syncDraft,
} from './flow-draft.ts';
import { assignOutcome, composeAsk, mentionHints } from './input-mentions.ts';
import { NOTICE_HOST, NOTICE_KIND, NOTICE_PLACE, NOTICE_TOPIC } from '../platform/tables.ts';
import { $ } from '../platform/dom.ts';
import { REQUEST_KIND, SAVE_MODE } from '../app/rules-tables.ts';
import { lookupPinSave, savedPin } from './api-save.ts';
import { isRegion, verdictLabel, viewerBlocked } from '../documents/state.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { composerPins, composerQueue, composerVerdict } from './state-seams.ts';
// The source of a failed save's message (platform/notices.ts). Queued pins and the pages' verdicts are written by the
// same request, and the message of the note still in the composer must not end with one of theirs.
const SAVE_SOURCE = 'composer-save';
/** Whether `pin` has the append of `text` that was written on `note` at `revision`: a later revision whose note goes
 * on from that one with the server's stamp and those words (api.md §메모 덧붙이기). Others may have added more since. */
function hasAppend(pin: Pin | null | undefined, note: string, revision: number, text: string) {
  const head = note ? note + '\n' : '',
    now = pin?.note || '';
  if (!pin || (pin.rev || 0) <= revision || !now.startsWith(head)) return false;
  const added = /^\(추가 \d{2}:\d{2}\) ([^]*)$/.exec(now.slice(head.length))?.[1];
  return added === text || !!added?.startsWith(text + '\n');
}
/**
 * Append once to the displayed pin revision; conflicts keep the draft, and undo can restore only that verified prior
 * note. An append whose answer was lost is looked for in the pin before it is called failed, and again when it is
 * pressed again - also on a page loaded since (keepSentDraft): the same words are not written twice.
 */
async function appendToPin(id: number, text: string) {
  if (COMPOSE.saving || viewerBlocked()) return;
  const prior = PINS.find((pin) => pin.id === id);
  if (!prior) {
    await composerPins().load();
    return;
  }
  setComposeSaving(true);
  syncComposeSaveButtons();
  const visit = captureVisit(),
    selection = COMPOSE.current,
    box = COMPOSE.box,
    priorNote = prior.note || '',
    fields = composeFields();
  const draft = savedDraftSnapshot();
  // The hints go along, as on a new pin and an edit: the pin's own first (its note's tags), then the ones picked for
  // this text - without them a name two people share would tag nobody, while the preview line names whom it tells.
  const hints = [...new Set((prior.mentions || []).concat(mentionHints($('#note'))))],
    body: Record<string, unknown> = { note_append: text, base_rev: prior.rev || 0 };
  if (hints.length) body.mentions = hints;
  const source = 'POST /api/pins/' + id + '/edit append',
    sentAt = sentKey(),
    request = JSON.stringify([META?.me?.login, 'append', id, text]),
    earlier = sentDraft(request);
  /** The append is in the pin, `revision` of it, written on the note `written`: close what sent it and offer its undo. */
  const appended = async (written: string, revision: number) => {
    removeDraft(sentAt);
    const closed = composeOwns(selection, box, visit, fields) || restoredDraftOwns(draft);
    if (composeOwns(selection, box, visit, fields)) {
      setComposeBox(null);
      cancelSelection(true);
      if (box) box.remove();
      syncDraft();
    } else if (restoredDraftOwns(draft)) {
      cancelSelection(true);
      syncDraft();
    } else clearSavedDraft(draft);
    const after = closed ? focusClosed() : null; // a composer opened while the pins reload keeps the focus (focusPlace)
    const chip = undoNote(
      NOTICE_PLACE.CHIP,
      translateTemplate('#{id} 에 덧붙였습니다', { id }),
      { label: '되돌리기', wait: true, fn: () => undoAppend(id, written, revision) },
      { pin: id, pending: true, label: translate('덧붙임') },
    );
    await composerPins().load();
    settleChip(chip);
    if (after) focusPlace(selection, id, after); // a focus the closed composer took goes to that pin's mark
  };
  try {
    if (earlier?.note !== undefined && earlier.rev !== undefined && hasAppend(prior, earlier.note, earlier.rev, text)) {
      sourceOk(source); // the failure said of it is over
      await appended(earlier.note, earlier.rev + 1);
      return;
    }
    const revision = prior.rev || 0;
    keepSentDraft(sentAt, { request, note: priorNote, rev: revision });
    const { status, data } = await api('POST /api/pins/{id}/edit', {
      id,
      body,
      what: '메모 덧붙이기',
      where: NOTICE_HOST.COMPOSER,
      intent: 'append',
      expect: [409],
    });
    // A browser sends a request again by itself when a kept connection ends unanswered: the second copy is refused by
    // the revision the first one made.
    if (status === 409 && !hasAppend(data.pin, priorNote, revision, text)) {
      bannerNote(
        NOTICE_HOST.COMPOSER,
        '다른 쪽이 이 핀을 먼저 바꿨습니다 — 최신 메모를 확인하고 다시 덧붙이세요',
        NOTICE_KIND.WARN,
        null,
        { source },
      );
      await composerPins().load();
      return;
    }
    await appended(priorNote, status === 409 ? revision + 1 : (data.pin.rev ?? revision + 1));
  } catch (error) {
    if (isApiError(error) && error.status && error.status < 500) return;
    // No answer is no refusal, nor is an error of a server or of a proxy before it: the list says whether the words are
    // there.
    if (!(await composerPins().load())) return;
    const revision = prior.rev || 0;
    if (!hasAppend(findAnyPin(id), priorNote, revision, text)) return;
    sourceOk(source);
    await appended(priorNote, revision + 1);
  } finally {
    setComposeSaving(false);
    syncComposeSaveButtons();
  }
}
// Undo of an append: the note goes back to what it was before (base_rev = the append's revision). Silent - the card
// shows it. Resolves with whether it went back (its chip waits for it, noticeAct).
async function undoAppend(id: number, note: string, revision: number | undefined): Promise<boolean> {
  let ok = false;
  try {
    await api('POST /api/pins/{id}/edit', {
      id,
      body: { note: note, base_rev: revision },
      what: '되돌리기',
      where: NOTICE_HOST.LIST,
      intent: 'append-undo',
    });
    ok = true;
    quietNote(translateTemplate('#{id} 메모를 되돌렸습니다', { id }));
  } catch (error) {}
  await composerPins().load();
  return ok;
}
// Saves the selection as a pin (or queues the save while pick runs). Saved: a chip '저장됨 [되돌리기]' on the new pin's
// mark for NOTICE_MS, visible with the phone's sheet folded; its [되돌리기] drops the pin again and - only once that
// delete went through - reopens the composer with the same selection and note. A failed undo keeps the pin and no
// composer (a second save would duplicate it); its failure's [다시 시도] runs the whole undo again. Failed save: a
// banner over the save row, whose button then reads [다시 저장] (api's save flag). A focus the closed composer took
// goes to the new pin's mark once it is drawn (focusPlace). When the picked text is gone from the manuscript (409
// source_changed) nothing is saved, and the banner asks for another pick, which the note stays for. A suggested edit
// goes along (suggestForSave); when the lines' text differs from its base (409 suggest_base_changed) nothing is saved,
// the draft stays, the editor shows the current text against it and the failure's banner offers [지금 원문으로 맞추기]. With verdict
// (a word of the document's, the composer's verdict row - which calls it only with a found selection: its buttons are
// off while the pick runs) the pin is a verdict pin: a fix request with no suggestion; its undo withdraws it and does
// not bring the composer back (verdictUndo, D10).
/** Save the submitted selection once, preserving any later edits as a draft and offering undo for the created pin. */
async function savePin(verdict?: string) {
  if (COMPOSE.saving) return;
  if (!COMPOSE.current) {
    if (COMPOSE.picking) togglePendingSave();
    return;
  } // pick hasn't finished yet - queue it (toggle) or cancel the pending save
  setComposeSaving(true);
  const visit = captureVisit();
  syncComposeSaveButtons();
  const selection = COMPOSE.current,
    box = COMPOSE.box,
    note = $('#note').value.trim();
  // [다시 저장] after a verdict's failed save carries that verdict again only while nothing the composer asks has
  // changed since that press (COMPOSE.intent: no new, cleared or restored selection, no rung or lines, kind or [제안
  // 수정] change - also one made back to where it was) and it still asks for a verdict pin: a fix request with [제안
  // 수정] off. Anything else is a plain pin's save. A change made while the failed request was still out leaves no
  // retry at all (the catch).
  const intent = COMPOSE.intent,
    retry = COMPOSE.retryVerdict;
  setComposeRetryVerdict(null);
  if (
    verdict === undefined &&
    retry &&
    retry.gen === intent &&
    retry.sel === selection &&
    KIND_NEW === REQUEST_KIND.FIX &&
    !SUGGEST_DRAFT.on
  )
    verdict = retry.key;
  let body: Record<string, unknown> = {
    file: selection.file,
    name: selection.name,
    page: selection.page,
    lo: selection.lo,
    hi: selection.hi,
    raw_lo: selection.raw_lo,
    raw_hi: selection.raw_hi,
    via: selection.via,
    score: selection.score,
    fill: selection.fill,
    rival: selection.rival,
    frac: selection.frac,
    note: note,
    quote: selection.quote,
    pdf_build: selection.pdf_build || undefined,
    src_mtime: selection.src_mtime, // the version these lines were shown in: the server follows their text from it
  };
  if (selection.scope) {
    body.scope = wireScope(selection.scope);
    body.kind = kindFor(selection.scope, selection.env);
  } else body.kind = selection.kind;
  if (isRegion(selection))
    body = {
      page: selection.page,
      frac: selection.frac,
      note: note,
      quote: selection.quote,
      pdf_build: selection.pdf_build || undefined,
    }; // view-only: page/region only
  // a figure pick: its element as el, the element's box as frac, its kind
  figureFields(body, selection.elSel, isRegion(selection) ? null : figureRung(selection));
  const doc = selection.doc || DOC || undefined;
  body.doc = doc;
  // The kind and the assignee are assignOutcome's answer for the note as it is at this moment - the answer the preview
  // line and the assignee row draw - never a value an earlier drawing left behind: a restored pick whose person cannot
  // be looked up yet is not sent. A pin created by the viewer always records an assignee (otherwise a legacy pin's
  // inference applies).
  const out = assignOutcome(composeAsk(SAVE_MODE.NEW));
  body.kind_req = out.kind;
  body.assignee = out.assignee;
  const hints = mentionHints($('#note'));
  if (hints.length) body.mentions = hints;
  const suggestion =
    isRegion(selection) || verdict
      ? null
      : suggestForSave(SUGGEST_DRAFT, suggestOff(selection, META ? META.kind : undefined));
  if (suggestion) body.suggest = suggestion;
  const plain = !verdict && !suggestion;
  if (verdict) {
    body.verdict = verdict;
    body.kind_req = REQUEST_KIND.FIX;
    // On a figure document the verdict is the figure's, whatever element the selection names (verdict/flow-line.ts
    // figureVerdictBody).
    const figureBody = composerVerdict().figureBody(selection);
    if (figureBody)
      body = Object.assign(
        figureBody,
        { note, doc: body.doc, kind_req: REQUEST_KIND.FIX, assignee: body.assignee },
        hints.length ? { mentions: hints } : {},
        { verdict },
      );
  }
  const fields = composeFields(),
    draft = savedDraftSnapshot();
  // The same location in a later selection or the same text sent by another person is a new request.
  const sentAt = sentKey(),
    login = META?.me?.login,
    request = JSON.stringify([visit, intent, login, fields, body]),
    asked = JSON.stringify([login, 'pin', body]);
  // A draft that came back with a page loaded since is the same request when it asks the same: its key is beside it.
  const earlier = isRestoredDraft() ? sentDraft(asked) : null,
    restored = earlier?.idem ? { request, idem: earlier.idem, top: earlier.top ?? 0 } : null,
    previous = COMPOSE.retrySave?.request === request ? COMPOSE.retrySave : restored;
  // Only an unambiguous server deletion at the press can authorize a replacement. A restore advances the revision.
  const droppedAtPress = new Map<number, number>(),
    activeAtPress = previous && DROPPED.length ? composerPins().serverActivePinIds() : null;
  if (activeAtPress) {
    for (const pin of DROPPED)
      if (pin.rev !== undefined && !activeAtPress.has(pin.id)) droppedAtPress.set(pin.id, pin.rev);
    for (const list of [OPEN_ALL, REVIEW_ALL, DONE_ALL]) for (const pin of list) droppedAtPress.delete(pin.id);
  }
  /** A different visit, person or selection cannot inherit a pending key or authorize another write. */
  const ownsRequest = () =>
    META?.me?.login === login && COMPOSE.intent === intent && composeOwns(selection, box, visit, fields);
  /** Release only the submitted draft. A later draft keeps its selection, text and focus even on a delayed save. */
  const finishDraft = () => {
    if (composeOwns(selection, box, visit, fields)) {
      setComposeBox(null);
      cancelSelection(true);
      if (box) box.remove();
    } else if (restoredDraftOwns(draft)) {
      cancelSelection(true);
    } else {
      clearSavedDraft(draft);
      return false;
    }
    syncDraft();
    return true;
  };
  // Cut off, or a selection whose lines were never found (offlinePick): the pin goes into this browser's queue and is
  // written when the connection is back (offline/flow.ts §Sending the queue). The composer closes as a save does, so
  // the next pin can be drawn straight away. A verdict is not kept this way - it is a word of the document's that only
  // the server's found place can carry - so it says so and keeps the selection for a retry. The save stays marked as
  // going until the queue has answered: let go before that, a second press while the store is still opening would keep
  // the same selection twice, under two keys, and reconnecting would write two pins.
  if (selection.offline || offlineNow()) {
    const done = () => {
      setComposeSaving(false);
      syncComposeSaveButtons();
    };
    if (verdict) {
      done();
      bannerNote(
        NOTICE_HOST.COMPOSER,
        translate('연결이 끊겨 판정은 쌓아 둘 수 없습니다 — 연결되면 판정 버튼을 다시 누릅니다'),
        NOTICE_KIND.ERR,
        null,
        { save: true, source: SAVE_SOURCE },
      );
      return;
    }
    // A suggested edit is checked against the source when it is written, and the source may not be the one it was
    // written against by then. It is not kept either: the note alone can be, with the switch off.
    if (suggestion) {
      done();
      bannerNote(
        NOTICE_HOST.COMPOSER,
        translate('연결이 끊겨 제안 수정은 쌓아 둘 수 없습니다 — [제안 수정]을 끄면 메모만 쌓아 둡니다'),
        NOTICE_KIND.ERR,
        null,
        { save: true, source: SAVE_SOURCE },
      );
      return;
    }
    let kept = false;
    sourceOk(SAVE_SOURCE); // the queue answers now: what the server said of an earlier press must not cover it
    try {
      kept = await composerQueue().save(
        selection,
        note,
        out,
        hints,
        previous ? { idem: previous.idem, top: previous.top } : undefined,
      );
    } finally {
      done();
    }
    if (kept) {
      removeDraft(sentAt);
      if (finishDraft()) focusClosed();
    }
    return;
  }
  const snapshot = selectionSnapshot();
  const question = out.kind === REQUEST_KIND.QUESTION;
  /** A refusal of this attempt cannot settle an earlier uncertain write. Only a known deletion permits a fresh key. */
  const write = async (attempt: typeof previous): Promise<PinSaved | null> => {
    setComposeRetrySave(attempt);
    const idem = composerQueue().keyed() ? attempt?.idem || composerQueue().key() : undefined,
      top = attempt?.top ?? topPinId();
    if (idem) keepSentDraft(sentAt, { request: asked, idem, top });
    let status = 0,
      data: PinSaved | SaveConflict | null = null;
    const ask = {
      body: { ...body, idem },
      what: verdict ? '판정 저장' : '핀 저장',
      where: NOTICE_HOST.COMPOSER,
      save: true,
      source: SAVE_SOURCE,
      expect: [409] as const,
      quietUnreached: true,
    };
    try {
      ({ status, data } = await api('POST /api/pin', ask));
      if (status !== 409 && !savedPin(data)) throw new Error('POST /api/pin answered no pin');
    } catch (error) {
      if (isApiError(error) && error.status && error.status < 500) throw error;
      // A timeout already waited out the connection. Let the queue ask by the original key on reconnect.
      const queue = plain && error instanceof Error && error.name === 'AbortError';
      const got = !queue && idem && composerQueue().keyed() ? await lookupPinSave(idem, doc, API_WAIT.READ) : null;
      if (!got || isRefusal(got)) {
        if (idem && ownsRequest()) setComposeRetrySave({ request, idem, top });
        if (queue) {
          sourceOk(SAVE_SOURCE); // the queue answers now: what the server said of an earlier press must not cover it
          if (await composerQueue().save(selection, note, out, hints, { idem, top })) {
            endFailedSaves();
            removeDraft(sentAt);
            if (finishDraft()) focusClosed();
            return null;
          }
        }
        // The server's own refusal (api()) and the queue's are said already; a request with no answer is said here.
        if (!queue && !isApiError(error)) apiFailed(ask, translate('서버에 닿지 않습니다'), true);
        throw error;
      }
      status = 200;
      data = got;
      sourceOk(SAVE_SOURCE);
    }
    // the expected 409 (the picked text is gone, a suggested edit's lines changed) is a refusal's body (isRefusal); a
    // pin saved is not
    if (status === 409 || isRefusal(data)) {
      saveRefused(selection, isRefusal(data) ? data : null, ask.what);
      return null;
    }
    if (!data.replay) return data;
    // Both the raw server pair and the local lists must agree. A pending confirmation or drop can hide a live row.
    const { id } = data,
      active = (await composerPins().loadServerPins()) ? composerPins().serverActivePinIds() : null,
      serverLive = active?.has(id),
      dropped = DROPPED.find((pin) => pin.id === id),
      live = findAnyPin(id);
    if (serverLive && live && !dropped) return data;
    if (!ownsRequest()) return null;
    if (active && !serverLive && !live && dropped && attempt && composerQueue().keyed()) {
      const revision = droppedAtPress.get(id);
      if (revision !== undefined && revision === dropped.rev) return write(null);
    }
    if (idem) setComposeRetrySave({ request, idem, top });
    const why = !active
      ? translate('서버에 닿지 않습니다')
      : serverLive || live
        ? translateTemplate('{name}{p} 바뀌었습니다', { name: translate('핀 목록'), p: '이' })
        : dropped
          ? translateTemplate('핀 #{id} 삭제됨', { id })
          : translateTemplate('핀 #{id} 이 없습니다', { id });
    apiFailed(ask, why, false);
    return null;
  };
  let data: PinSaved | null = null;
  try {
    data = await write(previous);
    if (!data) return;
    setComposeRetrySave(null);
    removeDraft(sentAt);
    const id = data.id;
    endFailedSaves(); // this save went through: its earlier failure is over
    const closed = finishDraft(),
      after = closed ? focusClosed() : null;
    if (SECTION_SEEN.open) SECTION_SEEN.open.add(id); // my own new pin is never 'new' on a collapsed header
    const undo: (run?: NoticeRun) => Promise<boolean> = verdict
      ? composerVerdict().undo(id)
      : async (run) => {
          const mine = run ? null : focusRun(),
            ok = await composerPins().drop(id, true, undo);
          if (mine) mine.stop();
          // A late answer whose person has moved on brings the composer back without the focus: noticeAct's run for the
          // chip's [되돌리기], this run's own watch for a failure's [다시 시도].
          const away = run ? run.away() : !!mine && mine.away();
          if (
            ok &&
            closed &&
            DOC === visit.doc &&
            !COMPOSE.current &&
            !COMPOSE.box &&
            !COMPOSE.picking &&
            !$('#note').value
          )
            restoreSelection(snapshot, !away);
          return ok;
        };
    const word = verdict ? verdictLabel(verdict) : '',
      figureRoot = verdict ? composerVerdict().figureRoot(selection) : null; // a figure's verdict names the figure
    const said =
      figureRoot && selection.page !== undefined
        ? translateTemplate('#{id} {word} 판정 저장됨 · {target} — 되돌리면 판정을 거둡니다', {
            id,
            word: word,
            target: composerVerdict().figureShort(selection.page, figureRoot),
          })
        : translateTemplate('#{id} 저장됨 · {word} 판정', { id, word: word });
    const chip = verdict
      ? undoNote(
          NOTICE_PLACE.CHIP,
          said,
          { label: '되돌리기', wait: true, fn: undo },
          {
            pin: id,
            pending: true,
            label: translateTemplate('#{id} 저장됨 · {word}', { id, word: verdictLabel(verdict) }),
          },
        )
      : undoNote(
          NOTICE_PLACE.CHIP,
          translateTemplate(question ? '질문 #{id} 저장됨 · pins.md 갱신' : '핀 #{id} 저장됨 · pins.md 갱신', { id }),
          { label: '되돌리기', wait: true, fn: undo },
          { pin: id, pending: true, label: translate('저장됨') },
        );
    if (!data.replay) await composerPins().load();
    settleChip(chip);
    if (after) focusPlace(selection, id, after); // a focus the closed composer took goes to the new pin's mark
  } catch (error) {
  } finally {
    if (verdict && !data) {
      if (COMPOSE.intent === intent) setComposeRetryVerdict({ key: verdict, sel: selection, gen: intent });
      else composerVerdict().dropped();
    }
    // [다시 저장] saves this verdict again, or the banner says it was dropped
    setComposeSaving(false);
    syncComposeSaveButtons();
  }
}
// A new pin's save the server answered 409: nothing was saved, the note and a suggested edit's draft stay, and the save
// row reads [다시 저장]. When the picked text is gone (source_changed) the message starts with what to do, since a
// narrow status line shows a message's title alone, and it goes with the next pick, as a hint on picking does
// (endTopic). When the selection's lines differ from the suggestion's base (suggest_base_changed), the editor shows
// the lines' current text against the draft and the banner over the save row offers [지금 원문으로 맞추기] (the draft
// keeps its text and takes that text as its base). Any other 409 is said as the failure of what was saved.
function saveRefused(selection: ComposerSelection, data: SaveConflict | null, what: string) {
  const source = SAVE_SOURCE,
    head = translateTemplate('{what} 실패', { what: translate(what) });
  if (data && data.reason === 'source_changed') {
    const pickAgain = '자리를 다시 골라 주세요 — 원고가 바뀌어 고른 글을 찾지 못했습니다';
    bannerNote(NOTICE_HOST.COMPOSER, pickAgain, NOTICE_KIND.ERR, null, {
      save: true,
      source,
      topic: NOTICE_TOPIC.PICK,
    });
    return;
  }
  if (!(data && data.reason === 'suggest_base_changed')) {
    bannerNote(NOTICE_HOST.COMPOSER, head + ' — ' + (errText(data) || 'HTTP 409'), NOTICE_KIND.ERR, null, {
      save: true,
      source,
    });
    return;
  }
  if (COMPOSE.current === selection && typeof selection.lo === 'number' && typeof selection.hi === 'number') {
    setSuggestCurrent({
      text: String(data.current || ''),
      file: selection.file || null,
      lo: selection.lo,
      hi: selection.hi,
    });
    renderSuggest(selection);
  }
  bannerNote(
    NOTICE_HOST.COMPOSER,
    head + ' — ' + translate('그사이 그 줄들의 원문이 바뀌었습니다'),
    NOTICE_KIND.ERR,
    {
      label: '지금 원문으로 맞추기',
      tip: '쓰던 글은 그대로 두고, 이 제안이 바꿀 원문을 지금 그 줄들의 글로 바꿉니다. 그다음 다시 저장합니다',
      fn: () => {
        const current = COMPOSE.current;
        if (!current) return;
        suggestRebase(
          SUGGEST_DRAFT,
          current,
          () => COMPOSE.current === current,
          () => {
            if (COMPOSE.current !== current) return;
            renderSuggest(current);
            renderOverlapBanner();
            saveDraftSoon();
          },
        );
      },
    },
    { save: true, source },
  );
}
export { appendToPin, savePin };
