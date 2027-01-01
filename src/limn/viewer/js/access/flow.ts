// ------------------------------------------------ Access management: reading the screen and sending its changes
// Only an owner has this screen: /api/access is owner-only, and nothing of it (the entry in [더보기], the dialog's
// contents) is drawn for anyone else - not hidden, not there (docs/handbook/viewer.md §접근 관리).
import { API_WAIT, api, isRefusal } from '../platform/api.ts';
import { NOTICE_HOST } from '../platform/tables.ts';
import { errText, translate } from '../platform/i18n.ts';
import { $, findMaybe } from '../platform/dom.ts';
import { isOwner } from '../app/state-people.ts';
import { showSheet } from '../layout/flow.ts';
import {
  ACCESS,
  CHECKED,
  STALE_AFTER_CHANGE,
  TOUCHED,
  PICKED_ROLE,
  TYPED_LOGIN,
  TYPED_ROLE,
  pickedRole,
  setAccess,
  setNote,
  setOffOpen,
  setResult,
  setStale,
  setTransitionOpen,
  setTypedLogin,
  setTypedRole,
} from './state.ts';
import { drawAccess } from './view.ts';
import { newlyAdmitted } from './rules.ts';
import './input.ts'; // Tab stays inside the open dialog

/** The text a confirmation of POST /api/access/managed must carry (security/http.py CONFIRM_MANAGED). */
const CONFIRM_MANAGED = 'manage access from the viewer';
/** The control the owner is on, by what it does and to whom: a draw makes its elements anew, so the focus is found
 * again by this. */
function controlKey(control: Element | null) {
  if (!(control instanceof HTMLElement) || !control.closest('#access-body')) return '';
  const { act, login, role, accCheck } = control.dataset;
  if (accCheck !== undefined) return 'check|' + accCheck;
  return act ? [act, login || '', role || ''].join('|') : control.id;
}
/** Draws the screen again and puts the focus back on the same control, in the login field with its caret or picked
 * letters; when that control is gone (a row that was pressed to leave, a transition that closed) the focus rests on the
 * dialog, as when it opened. */
function redraw() {
  const key = controlKey(document.activeElement);
  const wasInside = !!key;
  const typed = findMaybe(document, '#acc-login', HTMLInputElement);
  if (typed) setTypedLogin(typed.value); // the login being typed survives the draw
  const [start, stop, direction] = typed ? [typed.selectionStart, typed.selectionEnd, typed.selectionDirection] : [];
  drawAccess();
  if (!wasInside) return;
  const again = [...document.querySelectorAll('#access-body [data-act],#access-body input')].find(
    (element) => controlKey(element) === key,
  );
  if (again instanceof HTMLInputElement && again.type === 'text') {
    again.focus();
    again.setSelectionRange(start ?? again.value.length, stop ?? again.value.length, direction ?? undefined);
  } else if (again instanceof HTMLElement) again.focus();
  else $('#access').focus({ preventScroll: true });
}
/** Why a request failed, for the open dialog, where the owner can read it: a banner on the status line would stand under
 * the modal dialog (and under a phone's sheet). A refusal carries the server's words; an unreached server and any other
 * failure say so. */
function failure(what: string, error: unknown) {
  const body = error instanceof Error && 'data' in error ? error.data : null;
  const status = error instanceof Error && 'status' in error ? error.status : null;
  const why = errText(body) || (status ? 'HTTP ' + String(status) : translate('서버에 닿지 않습니다'));
  return what + ' — ' + why;
}
// The reads of GET /api/access as they were sent, and the oldest of them that may still be drawn: the one the screen was
// last drawn from, or the first one sent after a change that went through.
let readsSent = 0,
  readFrom = 0;
/** A change went through: a read sent before it may hold what the store held before it, so none of those is drawn. */
function dropEarlierReads() {
  readFrom = readsSent + 1;
}
/** Reads GET /api/access and draws the screen; the entry stays away until it answers, and for anyone but an owner
 * nothing is read. While the dialog is open a failed read is told inside it (and the screen is marked stale); before
 * that it is the status line's. A read that comes back after a later one was drawn, or that was sent before a change that
 * went through, is dropped: what the screen shows or says is newer. Answers false when the screen may now be behind the
 * store: this read failed, or nobody but an owner may read it. With keep, a read that fails leaves the open dialog as it
 * stands. A comparison opened for the way management stood before is closed: its press has gone through. */
async function loadAccess(keep = false) {
  if (!isOwner()) return false;
  const dialogOpen = $('#access').open;
  const what = translate('접근 정보 읽기'),
    read = ++readsSent;
  try {
    const answer = await api('GET /api/access', {
      what,
      where: NOTICE_HOST.LINE,
      silent: dialogOpen || keep,
      wait: API_WAIT.READ,
      retry: () => void loadAccess(), // no other press reads it again while the entry is not there
    });
    if (read < readFrom) return true;
    readFrom = read;
    setAccess(answer.data);
  } catch (error) {
    if (read < readFrom) return true;
    if (dialogOpen && !keep) {
      if (!STALE_AFTER_CHANGE) setStale(failure(what, error)); // that a change was made is said until the lists show it
      redraw();
    }
    return false;
  }
  const view = ACCESS;
  if (!view) return false;
  setStale('');
  if (view.managed) setTransitionOpen(false);
  else setOffOpen(false);
  // The transition's checks are rebuilt from the answer: whoever gets in today is checked, which is the state
  // the owner would keep and makes the default press a no-op. A row the owner has decided by hand is not
  // rebuilt - their answer stands as they left it, whether the read lands while they are choosing, after they
  // closed and opened the dialog again, or alongside a second read. TOUCHED is cleared only when the choices
  // have been used (a switch that went through), so nothing the owner did goes away without them seeing it.
  const decided = [...CHECKED].filter((login) => TOUCHED.has(login));
  CHECKED.clear();
  const transition = view.transition;
  if (transition) for (const login of transition.admitted_today) if (!TOUCHED.has(login)) CHECKED.add(login);
  for (const login of decided) CHECKED.add(login);
  redraw();
  return true;
}
/** Opens the access dialog, on the list. */
// Whether the page was opened at the access screen (/#access): the list of a server of several papers links to it there.
const ASKED_FOR = typeof window !== 'undefined' && window.location.hash === '#access';
/** The first read, at the page's start: opens the screen too when the address asks for it, and takes that out of the
 * address, so that the next visit opens the manuscript. */
async function bootAccess() {
  const here = window.location;
  if (ASKED_FOR && here.hash === '#access')
    window.history.replaceState(window.history.state, '', here.pathname + here.search);
  await loadAccess();
  if (ASKED_FOR) openAccess();
}
function openAccess() {
  if (!ACCESS) return;
  setTransitionOpen(false);
  setOffOpen(false);
  setNote('');
  setResult(null);
  redraw();
  showSheet($('#access'));
  // Always read again on open, not only after a failed read. This screen is one of two doors onto the same
  // files - `limn member` and another tab write them too - so what was read when the page booted may name
  // members who have gone, miss members who have arrived, or call the instance unmanaged after someone else
  // switched it on. The dialog opens at once on what is in hand and redraws when the answer lands.
  void loadAccess();
}
/** Says why a write was refused, inside the screen itself: a banner over the panel would stand behind the modal dialog,
 * and under a phone's sheet, where the owner cannot read it. The lists are read again under the message: a refusal is
 * often about a store another owner has changed since they were read. */
function refused(what: string, body: unknown) {
  setNote(what + ' — ' + (errText(body) || translate('바꾸지 못했습니다')));
  redraw();
  void loadAccess(true);
}
/** Says that a write failed or its answer never came. The store may have changed all the same, so the lists are read
 * again under the message. */
function unanswered(what: string, error: unknown) {
  setNote(failure(what, error));
  redraw();
  void loadAccess(true);
}
/** A write went through and the read after it did not: the lists on show are the old ones, so they are taken off the
 * screen and the owner is told the change was made. */
function afterWriteUnread(what: string) {
  setStale(what + ' — ' + translate('바뀌었지만 목록을 다시 읽지 못했습니다'), true);
  redraw();
}
/** The last change sent about each subject - a person by login, or how the instance admits (ADMISSION) - until the lists
 * read after it are drawn. */
const LAST_SENT = new Map<string, { change: string }>();
const ADMISSION = '';
/** Runs send for a change unless it is the last one sent about its subject and still on its way: the second press of a
 * double click (or of a held Enter) asks for what the first is asking, and its answer - "already a member", or nobody
 * newly let in - would be told over the first one's. After another change about the same subject the press asks for
 * something new. */
async function sendOnce(subject: string, change: string, send: () => Promise<void>) {
  if (LAST_SENT.get(subject)?.change === change) return;
  const sent = { change };
  LAST_SENT.set(subject, sent);
  try {
    await send();
  } finally {
    if (LAST_SENT.get(subject) === sent) LAST_SENT.delete(subject);
  }
}
type MemberEndpoint = 'POST /api/members/add' | 'POST /api/members/role' | 'POST /api/members/remove';
/** What a member change asks for: whom it is about, and for some the role and the name. */
type MemberChange = { login: string; role?: string; name?: string };
/** Sends one member change, once (sendOnce). */
function sendMember(endpoint: MemberEndpoint, body: MemberChange, what: string, done?: () => void) {
  const change = endpoint + ' ' + JSON.stringify(body);
  void sendOnce(body.login, change, () => changeMember(endpoint, body, what, done));
}
/** The change itself: sends it and reads the screen again, so the rows show what the store now holds. */
async function changeMember(endpoint: MemberEndpoint, body: MemberChange, what: string, done?: () => void) {
  setNote('');
  setResult(null);
  try {
    const answer = await api(endpoint, {
      body,
      what,
      silent: true,
      wait: API_WAIT.SAVE,
      expect: [400, 409] as const,
    });
    if (isRefusal(answer.data)) {
      refused(what, answer.data);
      return;
    }
  } catch (error) {
    unanswered(what, error);
    return;
  }
  dropEarlierReads();
  if (done) done(); // what a change that went through leaves behind (the typed login) is cleared
  if (!(await loadAccess())) afterWriteUnread(what);
  LAST_PRESS.drawnAt = performance.now();
}
/** [들이기] under the list: the login typed in and the role beside it. */
function addTyped() {
  const field = findMaybe(document, '#acc-login', HTMLInputElement);
  const login = field ? field.value.trim() : '';
  if (!login) {
    if (field) field.focus();
    return;
  }
  sendMember('POST /api/members/add', { login, role: TYPED_ROLE }, translate('멤버 들이기'), () => {
    // the draw that follows reads the field, so it is emptied first: the one on screen, since a draw makes it anew.
    // Another login typed meanwhile stays
    const shown = findMaybe(document, '#acc-login', HTMLInputElement);
    if (shown && shown.value.trim() === login) shown.value = '';
    if (TYPED_LOGIN.trim() === login) setTypedLogin('');
  });
}
/** Sends the transition: the checked settable rows become the member list, and the flag goes on. */
async function applyManaged() {
  const view = ACCESS,
    transition = view && view.transition;
  if (!transition) return;
  const members = transition.settable
    .filter((member) => CHECKED.has(member.login))
    .map((member) => ({ login: member.login, role: member.role }));
  const what = translate('화면 관리로 전환');
  const previewed = newlyAdmitted(transition, CHECKED).map((member) => member.login);
  setNote('');
  setResult(null);
  try {
    const answer = await api('POST /api/access/managed', {
      body: { managed: true, members, confirm: CONFIRM_MANAGED },
      what,
      silent: true,
      wait: API_WAIT.SAVE,
      expect: [400, 409] as const,
    });
    if (isRefusal(answer.data)) {
      refused(what, answer.data);
      return;
    }
    dropEarlierReads();
    TOUCHED.clear(); // the choices were used; the next screen starts from what the server now holds
    setResult({ done: answer.data, previewed }); // what the screen says next is the server's count, not the preview's
  } catch (error) {
    unanswered(what, error);
    return;
  }
  setTransitionOpen(false);
  if (!(await loadAccess())) afterWriteUnread(what);
}
/** Sends the press that turns management off: the same endpoint, with the confirmation phrase and no member list -
 * turning off changes no row, so the viewer and editor rows are left as they are (security/http.py _targets). What
 * the screen reports afterwards is the server's own count, as the switch's is. */
async function applyOff() {
  const view = ACCESS,
    preview = view && view.off_preview;
  if (!preview) return;
  const what = translate('접근 관리 끄기');
  // what the server will count as newly admitted; with no list to go back to ("everyone") it counts nobody
  const previewed = preview.after_everyone ? [] : [...preview.newly_admitted];
  setNote('');
  setResult(null);
  try {
    const answer = await api('POST /api/access/managed', {
      body: { managed: false, confirm: CONFIRM_MANAGED },
      what,
      silent: true,
      wait: API_WAIT.SAVE,
      expect: [400, 409] as const,
    });
    if (isRefusal(answer.data)) {
      refused(what, answer.data);
      return;
    }
    dropEarlierReads();
    TOUCHED.clear(); // the choices were used; the next screen starts from what the server now holds
    setResult({ done: answer.data, previewed });
  } catch (error) {
    unanswered(what, error);
    return;
  }
  setOffOpen(false);
  if (!(await loadAccess())) afterWriteUnread(what);
}
/** How long after the rows were drawn anew a press at the spot of the last one still counts as its second, ms: about
 * what it takes to see that another name stands there. */
const ROWS_HOLD_MS = 1000;
/** How far apart two presses of a finger at one spot may land, px: less than a row's height. */
const SAME_SPOT_PX = 24;
/** Where the last press that changed a person landed, and when the rows were last drawn after a change. */
const LAST_PRESS = { x: 0, y: 0, drawnAt: -Infinity };
/** Whether a press on a person's button is the second one of a pair, which changes nobody. The rows move as soon as a
 * person is let in or taken out, or the message above them goes, so a second press at the same spot lands on another
 * person's button - the browser calls it a double click (event.detail) only when it is quick. A press from the keyboard
 * (detail 0) is on the control that has the focus and never strays. Any other press is noted as the last one. */
function strayPress(press: MouseEvent) {
  if (press.detail > 1) return true;
  const sameSpot =
    Math.abs(press.clientX - LAST_PRESS.x) < SAME_SPOT_PX && Math.abs(press.clientY - LAST_PRESS.y) < SAME_SPOT_PX;
  if (press.detail && sameSpot && performance.now() - LAST_PRESS.drawnAt < ROWS_HOLD_MS) return true;
  LAST_PRESS.x = press.clientX;
  LAST_PRESS.y = press.clientY;
  return false;
}
/** Every action of the access screen, by its data-act; answers whether it was one of them. press is the click itself:
 * the second of a pair changes nobody (strayPress). */
function accessAction(act: string | undefined, control: HTMLElement, press: MouseEvent) {
  const login = control.dataset.login || '',
    role = control.dataset.role || '';
  switch (act) {
    case 'access-open':
      openAccess();
      return true;
    case 'access-close':
      $('#access').close();
      return true;
    case 'access-again':
      void loadAccess();
      return true;
    case 'access-role':
      if (strayPress(press)) return true;
      sendMember('POST /api/members/role', { login, role }, translate('역할 바꾸기'));
      return true;
    case 'access-pick':
      PICKED_ROLE.set(login, role);
      redraw();
      return true;
    case 'access-typed-role':
      setTypedRole(role);
      redraw();
      return true;
    case 'access-remove':
      if (strayPress(press)) return true;
      sendMember('POST /api/members/remove', { login }, translate('멤버 빼기'));
      return true;
    case 'access-admit': {
      if (strayPress(press)) return true;
      // the name the tailnet gave (none when it gave none), so the member row reads it; the role is the one its own
      // chooser holds
      const user = ACCESS && ACCESS.tailnet.users.find((one) => one.login === login);
      sendMember(
        'POST /api/members/add',
        { login, role: pickedRole(login), ...(user && user.name ? { name: user.name } : {}) },
        translate('멤버 들이기'),
      );
      return true;
    }
    case 'access-add':
      addTyped();
      return true;
    case 'access-manage':
      setTransitionOpen(true);
      redraw();
      return true;
    case 'access-manage-cancel':
      setTransitionOpen(false);
      redraw();
      return true;
    case 'access-manage-apply':
      void sendOnce(ADMISSION, act + ' ' + [...CHECKED].sort().join(' '), applyManaged);
      return true;
    case 'access-off':
      setOffOpen(true);
      redraw();
      return true;
    case 'access-off-cancel':
      setOffOpen(false);
      redraw();
      return true;
    case 'access-off-apply':
      void sendOnce(ADMISSION, act, applyOff);
      return true;
    case undefined: // the control matched [data-act], so the attribute is there
    default:
      return false;
  }
}
// The transition's checkboxes: they change the drawn summary, and they are not buttons.
document.addEventListener('change', (event) => {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  const login = target.dataset.accCheck;
  if (login === undefined) return;
  TOUCHED.add(login); // the owner has decided this row: a read that lands later leaves it alone
  if (target.checked) CHECKED.add(login);
  else CHECKED.delete(login);
  redraw();
});

export { accessAction, bootAccess, loadAccess, openAccess };
