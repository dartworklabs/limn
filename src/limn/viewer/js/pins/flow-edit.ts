// ------------------------------------------------ Edit
import { PINS, rendersInBrowser, EDITOR, setEditorCurrent, setEditorSaving } from '../app/state.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { findElement } from '../platform/dom.ts';
import { errText, translateTemplate, translate, TIP_TEXT } from '../platform/i18n.ts';
import { api, isRefusal } from '../platform/api.ts';
import { bannerNote, quietNote } from '../platform/notices.ts';
import { viaDoc } from '../documents/flow-switch.ts';
import { keepUnread, kindFor, onLines, sourceReads, wireScope } from '../composer/view-levels.ts';
import { pinPlace } from '../pdf/view-figure.ts';
import { editCardLevels } from '../markdown/view-levels.ts';
import {
  editDocKind,
  renderEditSuggest,
  suggestForEdit,
  suggestOfPin,
  suggestOff,
  suggestRebase,
} from '../composer/flow-suggest.ts';
import { assigneeOf, isQuestion } from './view-card-parts.ts';
import { drawPins, jumpPin, loadPins } from './flow-list.ts';
import { mentionHints, mentionPreview } from '../composer/input-mentions.ts';
import { NOTICE_HOST, NOTICE_KIND } from '../platform/tables.ts';
import { pinState } from '../app/rules-pins.ts';
import { REQUEST_KIND, PIN_STATE } from '../app/rules-tables.ts';
import { verdictOf } from '../app/rules-pins.ts';
import { peopleName } from '../app/state-people.ts';
import { withDocQuery, isRegion, pdoc, viewerBlocked } from '../documents/state.ts';
import { levelOf } from '../documents/rules.ts';
import { editNote, autoGrow } from '../composer/view-text.ts';
import { editDirty, syncEditSaveButton, renderEdit } from './view-edit.ts';

// A dirty edit card survives document switches, so only replacement or cancellation revokes its pending response.
function editorOwns(card: EditCard) {
  return EDITOR.current === card;
}
/** What an open card's fields are compared with to tell what the person changed: the pin as stored. */
function cardBaseline(pin: Pin, mentions: readonly string[]): EditCard['orig'] {
  return {
    lo: pin.lo,
    hi: pin.hi,
    scope: pin.scope || null,
    note: pin.note || '',
    mentions,
    kind_req: isQuestion(pin) ? REQUEST_KIND.QUESTION : REQUEST_KIND.FIX,
    assignee: assigneeOf(pin),
  };
}
/** Whether the card's note or the people picked in it differ from what the card was compared with last. */
function noteChanged(card: EditCard) {
  const field = editNote(card);
  return (
    field.value !== card.orig.note || JSON.stringify(mentionHints(field)) !== JSON.stringify(card.orig.mentions || [])
  );
}
/** Take the stored pin into a card whose save, or whose re-place, it refused. The note, kind, assignee and suggestion the person changed
 * stay; what they left alone, and the place, follow the pin, so that saving again writes only their own changes. A note
 * both sides changed stays too, with the stored one in `theirs` until the person chooses (editTheirs). Answers whether
 * the pin already says all that the card does: a save whose answer was lost is refused like a rival's. */
function takeStored(card: EditCard, pin: Pin): boolean {
  const field = editNote(card),
    was = card.orig,
    note = pin.note || '',
    placed =
      (card.lo === was.lo && card.hi === was.hi && card.scope === was.scope) ||
      (card.lo === pin.lo && card.hi === pin.hi && card.scope === (pin.scope || null));
  let mentions = (pin.mentions || []).filter((login) => note.includes('@' + peopleName(login)));
  if (!noteChanged(card)) {
    field.value = note;
    field._mentions = new Set(pin.mentions || []);
    mentions = mentionHints(field);
    autoGrow(field);
    mentionPreview(field);
  } else if (note !== was.note && note !== field.value) {
    card.theirs = note;
    card.overwrite = false;
  }
  const stored = cardBaseline(pin, mentions);
  if (card.kind_req === was.kind_req) card.kind_req = stored.kind_req;
  if (card.assignee === was.assignee) card.assignee = stored.assignee;
  if (suggestForEdit(card.sg, suggestOff(card, editDocKind(card))) === undefined) card.sg = suggestOfPin(pin);
  else card.sg.had = pin.suggest ? { base: pin.suggest.base, text: pin.suggest.text } : null;
  Object.assign(card, {
    base_rev: pin.rev,
    lo: pin.lo,
    hi: pin.hi,
    scope: pin.scope || null,
    file: pin.file,
    pinEl: pin.el || null,
    orig: stored,
  });
  return placed && !editDirty();
}
/** Capture editable card values independently of its mutable range, mention hints, and controls - the suggested edit's
 * switch, text and base among them. */
function editFields(card: EditCard) {
  return JSON.stringify({
    note: editNote(card).value,
    mentions: Array.from(editNote(card)._mentions || []),
    lo: card.lo,
    hi: card.hi,
    scope: card.scope,
    kind_req: card.kind_req,
    assignee: card.assignee,
    sg: { on: card.sg.on, text: card.sg.text, base: card.sg.base },
  });
}
// Opens the edit card for pin `id` (the pin's document is switched to first) and focuses its note: builds the card
// markup, records the pin's current values as the editor's baseline (EDITOR.current, including a figure pin's element)
// and loads the snippet and range ladder. An edit already open on that pin is left as it is.
/**
 * Open an editable card with independent original mention hints, preserving the pin's identity and revision baseline.
 */
function openEdit(id: number) {
  if (viaDoc(id, openEdit)) return;
  const pin = PINS.find((listed) => listed.id === id);
  if (!pin) return;
  if (document.body.classList.contains('revision-open')) jumpPin(id);
  if (EDITOR.current && EDITOR.current.id === id) return;
  const cardElement = document.createElement('div');
  cardElement.className = 'edit';
  setHtml(
    cardElement,
    html`<div class="e-kind seg kind-seg" role="radiogroup" aria-label="핀 종류"><button data-act="e-kind" data-kind="fix" role="radio" data-tip="고쳐 달라는 요청">수정 요청</button>\
<button data-act="e-kind" data-kind="question" role="radio" data-tip="${TIP_TEXT.question}">질문</button></div>\
<textarea class="e-note" rows="3" aria-label="메모 고치기" data-tip="메모를 고칩니다. ⌘ Enter / Ctrl+Enter 저장, Esc 취소"></textarea><div class="m-preview" aria-live="polite" hidden></div>\
<div class="e-qhint q-hint" role="status" hidden>${lucideIcon('circle-question-mark')}<span>질문처럼 보입니다 —</span><button data-act="e-kind" data-kind="question" data-tip="이 핀을 질문으로 바꿉니다">질문으로 보내기</button></div>\
<div class="e-assign assign-row" role="radiogroup" aria-label="담당" hidden></div>\
<div class="e-sg-row sg-row"><button class="btn-ghost sg-tg hit" role="switch" aria-checked="false" data-act="sg-toggle" \
data-tip="이 줄 범위를 바꿀 글을 직접 씁니다. 끄고 저장하면 이 핀의 제안 수정을 지웁니다"><span class="sg-sw" aria-hidden="true"></span><span class="lbl">제안 수정</span></button>\
<span class="sg-why tip-read" hidden></span></div>\
<div class="sg e-sg" hidden><textarea class="sg-text e-sg-text" rows="2" spellcheck="false" autocapitalize="off" autocomplete="off" aria-label="제안 문안" \
placeholder="이 줄들을 바꿀 글 (비우면 이 줄들을 지웁니다)" data-tip="이 줄 범위를 바꿀 글입니다. ⌘ Enter / Ctrl+Enter 저장, Esc 취소"></textarea>\
<div class="sg-note q-hint" aria-live="polite" hidden></div><div class="sg-cc q-hint" aria-live="polite" hidden></div><div class="sg-cur" hidden></div></div>\
<div class="e-sg-ro" hidden></div>\
<div class="rg-cap e-cap" aria-live="polite" aria-atomic="true"></div>\
<div class="e-levels seg lad" role="radiogroup" aria-label="범위" data-rungs="0" tabindex="-1"></div>\
<div class="xp e-xp" hidden></div>\
<pre class="e-snip wrap" translate="no">${translate('원문 읽는 중…')}</pre>\
<div class="e-acts"><button class="btn-sm b-repick" data-act="repick" data-tip="${TIP_TEXT.repick}">위치 다시 잡기</button>\
<button class="btn-sm b-ecancel" data-act="ecancel" data-tip="${TIP_TEXT.ecancel}">취소</button>\
<button class="btn-sm btn-default b-esave" data-act="esave" data-tip="${TIP_TEXT.esave}">저장</button></div>`,
  );
  const noteField = findElement(cardElement, '.e-note', HTMLTextAreaElement);
  noteField.value = pin.note || '';
  noteField._mentions = new Set(pin.mentions || []);
  autoGrow(noteField);
  mentionPreview(noteField);
  const card: EditCard = {
    id,
    el: cardElement,
    base_rev: pin.rev || 0,
    file: pin.file,
    name:
      pin.name ||
      String(pin.file || pin.pdf || '')
        .split('/')
        .pop() ||
      '',
    lo: pin.lo,
    hi: pin.hi,
    scope: pin.scope || null,
    kind: pin.kind,
    env: null,
    levels: [],
    n_lines: null,
    snippet: '',
    orig: cardBaseline(pin, mentionHints(noteField)),
    assignee: assigneeOf(pin),
    doc: pdoc(pin),
    region: isRegion(pin),
    pinEl: pin.el || null,
    page: pinPlace(pin).page,
    quote: pin.quote || '',
    kind_req: isQuestion(pin) ? REQUEST_KIND.QUESTION : REQUEST_KIND.FIX,
    sg: suggestOfPin(pin),
  };
  setEditorCurrent(card);
  if (card.region) cardElement.classList.add('region');
  // a verdict pin keeps its verdict and target (D3): only the note and the assignee are edited
  if (verdictOf(pin)) cardElement.classList.add('verdict');
  drawPins();
  renderEdit();
  noteField.focus();
  editSnip(true);
}
// The open card's source text, and with withLevels the range ladder round its lines (?levels=1) - on opening and
// after a save or a re-place, which may have moved them. Never ?boxes=1: the card draws no box of its own (a saved
// pin's mark is what GET /api/pins answers) and the server runs a process per line of every rung to answer one
// (docs/handbook/viewer.md §핀 마크의 조각, composer/view-levels.ts refetchSnip).
async function editSnip(withLevels: boolean) {
  const card = EDITOR.current;
  if (!card) return;
  if (card.region) {
    card.snippet = card.quote
      ? translateTemplate('영역 글자: {text}', { text: card.quote })
      : translate('(영역 글자 없음)');
    renderEdit();
    return;
  } // view-only: there is no source line
  try {
    const { status, data } = await api('GET /api/snippet', {
      query: withDocQuery(
        '?file=' +
          encodeURIComponent(String(card.file)) +
          '&lo=' +
          card.lo +
          '&hi=' +
          card.hi +
          (withLevels ? '&levels=1' : ''),
        card.doc,
      ),
      what: '원문 읽기',
      ...(onLines(card) && { source: sourceReads(card) }),
      expect: [400],
    });
    if (EDITOR.current !== card) return;
    if (status === 400 || isRefusal(data)) {
      card.snippet =
        translate('원문을 읽지 못했습니다') + ' — ' + errText(data) + '\n' + translate('위치 다시 잡기로 고치세요.');
      renderEdit();
      return;
    }
    card.snippet = data.snippet;
    card.n_lines = data.n_lines;
    // a Markdown pin's rungs come from the drawn document
    const markdownRungs = withLevels && rendersInBrowser(editDocKind(card)) ? editCardLevels(card) : null;
    if (markdownRungs) card.levels = markdownRungs;
    else if (withLevels && data.levels && !rendersInBrowser(editDocKind(card))) {
      card.levels = data.levels;
      if (!card.scope || !levelOf(card, card.scope)) {
        const matching = card.levels.find((rung) => rung.lo === card.lo && rung.hi === card.hi);
        if (matching && !card.scope) card.scope = null;
      }
    }
    renderEdit();
  } catch (error) {
    if (onLines(card)) keepUnread(card, error, () => void editSnip(withLevels));
  }
}
function growEditedField(event: Event) {
  const target = event.target;
  if (
    target instanceof HTMLElement &&
    (target.classList.contains('e-note') || target.classList.contains('r-text') || target.id === 'note')
  )
    autoGrow(target);
}
function cancelEdit() {
  setEditorCurrent(null);
  drawPins();
}
// Saves the open edit card (POST /api/pins/<id>/edit with `base_rev`): only what changed is sent - the note and its
// hints, the kind, the assignee, the suggested edit (suggestForEdit: set, replaced, or null to remove it) and, when the
// lines or the ladder rung moved, lo/hi with scope and kind. Nothing changed just closes the card. On 409
// suggest_base_changed nothing was saved: the card keeps its draft, shows the lines' current text against it and the
// banner offers [지금 원문으로 맞추기]. On 409 for a closed pin (error===done), the card retains its note against the
// latest stored range and a warning banner says only the note can still be changed. The next save then leaves the
// suggested edit out while there is anything else to send, and the card stays open with it (suggestKept). On any other
// 409 (a rival edit) the card adopts the stored pin's rev, range, scope, file and element, and a banner says so. A saved
// edit is silent (the card shows it; read out only). Always reloads the pins. A viewer role and a save already under way
// send nothing.
/**
 * Submit one edit revision, including hint-only changes; later input keeps the card open against the successful
 * response's baseline.
 */
async function saveEdit() {
  const card = EDITOR.current;
  if (!card || EDITOR.saving || viewerBlocked()) return;
  const note = editNote(card).value,
    body: {
      base_rev: number | undefined;
      note?: string;
      kind_req?: string;
      assignee?: string;
      mentions?: ReturnType<typeof mentionHints>;
      lo?: number;
      hi?: number;
      scope?: ReturnType<typeof wireScope>;
      kind?: ReturnType<typeof kindFor>;
      suggest?: ReturnType<typeof suggestForEdit>;
    } = { base_rev: card.base_rev };
  if (noteChanged(card)) body.note = note;
  // A rival edit changed the note since the card opened (theirs, shown in the banner): the card's note is not saved
  // over it until the person chooses [내 메모로 덮어쓰기] - otherwise a second [저장] would write over an agent's
  // addition unseen.
  if (body.note !== undefined && card.theirs != null && !card.overwrite && card.theirs !== note) {
    editTheirs(card);
    return;
  }
  if (card.kind_req && card.kind_req !== card.orig.kind_req) body.kind_req = card.kind_req;
  if (card.assignee && card.assignee !== card.orig.assignee) body.assignee = card.assignee;
  if (body.note !== undefined) {
    const noteHints = mentionHints(editNote(card));
    if (noteHints.length) body.mentions = noteHints;
  }
  // A figure pin's ladder here is raw/lines only (no element rungs): a rung press alone would trade the element's kind
  // for 'lines', so only changed lines are sent; the pin keeps its el either way (a range edit is not a loc).
  if (
    card.lo !== card.orig.lo ||
    card.hi !== card.orig.hi ||
    (!card.pinEl && (card.scope || null) !== (card.orig.scope || null))
  ) {
    body.lo = card.lo;
    body.hi = card.hi;
    if (card.scope) {
      body.scope = wireScope(card.scope);
      body.kind = kindFor(card.scope, card.env);
    }
  }
  const suggestion = suggestForEdit(card.sg, suggestOff(card, editDocKind(card)));
  // A closed pin refuses a suggested edit and all that is sent with it, so the rest goes without it. Alone it is sent
  // again: the pin may be open by now, and only the server knows.
  const unsent = suggestion !== undefined && !!card.noteOnly && Object.keys(body).length > 1;
  if (suggestion !== undefined && !unsent) body.suggest = suggestion;
  if (Object.keys(body).length === 1) {
    cancelEdit();
    return;
  }
  const fields = editFields(card),
    hints = mentionHints(editNote(card));
  let reopened = false;
  setEditorSaving(true);
  syncEditSaveButton();
  try {
    const { status, data } = await api('POST /api/pins/{id}/edit', {
      id: card.id,
      body,
      what: '핀 수정',
      where: NOTICE_HOST.LIST,
      expect: [409],
      intent: 'edit',
    });
    if (status === 409) {
      if (isRefusal(data) && data.reason === 'suggest_base_changed') {
        editSuggestRefused(card, data);
        return;
      }
      const closed = isRefusal(data) && data.error === PIN_STATE.DONE;
      if (editorOwns(card)) {
        const untouched = editFields(card) === fields;
        if (takeStored(card, data.pin) && untouched) {
          setEditorCurrent(null);
          quietNote(translateTemplate('핀 #{id} 수정됨', { id: card.id }));
          await loadPins();
          return;
        }
        card.noteOnly = closed;
        editSnip(true);
      }
      if (closed && suggestion !== undefined) suggestKept(card.id);
      else if (closed)
        bannerNote(
          NOTICE_HOST.LIST,
          translateTemplate('핀 #{id} 은 이미 닫혀 범위를 바꿀 수 없습니다 — 메모만 고칠 수 있습니다', { id: card.id }),
          NOTICE_KIND.WARN,
        );
      else if (editorOwns(card) && card.theirs != null && !card.overwrite) editTheirs(card);
      else
        bannerNote(
          NOTICE_HOST.LIST,
          '다른 쪽(에이전트나 자동 줄 맞춤)이 이 핀을 먼저 바꿨습니다 — 최신 위치를 불러왔습니다',
          NOTICE_KIND.WARN,
        );
      await loadPins();
      return;
    }
    if (editorOwns(card)) {
      card.theirs = null;
      card.overwrite = false;
      if (editFields(card) === fields && !unsent) setEditorCurrent(null);
      else {
        const pin = data.pin;
        card.base_rev = pin.rev;
        card.pinEl = pin.el || null;
        card.orig = cardBaseline(pin, hints);
        card.sg.had = pin.suggest ? { base: pin.suggest.base, text: pin.suggest.text } : null;
        card.noteOnly = pinState(pin) !== PIN_STATE.OPEN;
        reopened = unsent && !card.noteOnly;
        if (unsent && card.noteOnly) suggestKept(card.id);
      }
    }
    quietNote(translateTemplate('핀 #{id} 수정됨', { id: card.id }));
    await loadPins();
  } catch (error) {
  } finally {
    setEditorSaving(false);
    syncEditSaveButton();
  }
  // what was left out for a closed pin that turned out to be open again
  if (reopened && editorOwns(card)) await saveEdit();
}
/** Say on the list's banner that pin `id` was closed meanwhile and did not take the card's suggested edit: a closed pin
 * takes a note but no suggestion. The card keeps the text, which can be saved once the pin is open again. */
function suggestKept(id: number) {
  bannerNote(
    NOTICE_HOST.LIST,
    translateTemplate(
      '핀 #{id} 은 이미 닫혀 제안 수정을 저장하지 않았습니다 — 메모만 고칠 수 있습니다. 제안은 핀을 다시 연 뒤 저장하세요',
      { id },
    ),
    NOTICE_KIND.WARN,
  );
}
// A rival edit wrote another note while the card was open (card.theirs): the banner shows that note whole and offers
// [내 메모로 덮어쓰기]; the card keeps the person's text, and [저장] alone does not write over theirs.
function editTheirs(card: EditCard) {
  const theirs = card.theirs == null ? '' : card.theirs;
  bannerNote(
    NOTICE_HOST.LIST,
    translateTemplate('핀 #{id} 메모를 저장하지 않았습니다 · 그사이 다른 곳에서 메모가 바뀌었습니다', { id: card.id }) +
      ' — ' +
      translateTemplate('지금 메모: {note}', { note: theirs || translate('(빈 메모)') }),
    NOTICE_KIND.WARN,
    {
      label: '내 메모로 덮어쓰기',
      tip: '지금 메모를 읽은 뒤, 카드의 메모로 바꿉니다',
      fn: () => {
        if (!editorOwns(card)) return;
        card.overwrite = true;
        saveEdit();
      },
    },
    { source: 'POST /api/pins/' + card.id + '/edit edit', literal: true },
  );
}
// An edit the server answered 409 suggest_base_changed: nothing was saved and the card keeps its draft. The editor
// shows the lines' current text against the draft and the list's banner offers [지금 원문으로 맞추기] (the draft keeps
// its text and takes that text as its base); then [저장] again. A card that holds a suggestion is a line pin's, so it
// has its lines.
function editSuggestRefused(card: EditCard, data: PinConflict) {
  if (editorOwns(card)) {
    const { lo: low, hi: high } = card;
    if (low !== undefined && high !== undefined)
      card.sg.current = { text: String(data.current || ''), file: card.file || null, lo: low, hi: high };
    renderEdit();
  }
  bannerNote(
    NOTICE_HOST.LIST,
    translateTemplate('핀 #{id} 수정 실패', { id: card.id }) +
      ' — ' +
      translate('그사이 그 줄들의 원문이 바뀌었습니다'),
    NOTICE_KIND.ERR,
    {
      label: '지금 원문으로 맞추기',
      tip: '쓰던 글은 그대로 두고, 이 제안이 바꿀 원문을 지금 그 줄들의 글로 바꿉니다. 그다음 다시 저장합니다',
      fn: () => {
        if (editorOwns(card))
          suggestRebase(
            card.sg,
            card,
            () => editorOwns(card),
            () => {
              if (editorOwns(card)) renderEditSuggest(card);
            },
          );
      },
    },
    { source: 'POST /api/pins/' + card.id + '/edit edit' },
  );
}

export { growEditedField, cancelEdit, editSnip, openEdit, saveEdit, takeStored };
