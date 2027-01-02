// ------------------ Auto sync - lightweight meta polling (docs/handbook/build-sync.md §자동 동기화 (가벼운 meta 폴링))
import { DOC, DOC_SEQ, META_BY, SWITCHSEQ, rendersInBrowser } from '../app/state.ts';
import { translateTemplate, translate } from '../platform/i18n.ts';
import { API_WAIT, api } from '../platform/api.ts';
import { announce, digestBegin, digestSoon, lineNote, sourceOk } from '../platform/notices.ts';
import { drawDocTabs } from './view-tabs.ts';
import { switchDoc } from './flow-switch.ts';
import { updateStaleBadge, updateSyncBadge } from './view-meta.ts';
import { BUILD, pollBuild } from './flow-build.ts';
import { DIGEST_TAIL_MS, awayTitle, checkDocUpdate, expectUpdate } from './flow-updates.ts';
import { checkVersion, versionDue, POLL_FAILS, setPollFails } from './flow-connection.ts';
import { NOTICE_KIND } from '../platform/tables.ts';
import { $ } from '../platform/dom.ts';
import { BUILD_STATE, SYNC_STATE } from '../app/rules-tables.ts';
import { isMarkdownDoc, docInfo, withDocQuery } from './state.ts';
import {
  documentPins,
  documentWork,
  markdownSurface,
  offlineQueue,
  pinNotifications,
  splitPane,
} from './state-seams.ts';
import { drawStatus } from './view-status.ts';
import { buildFailureSource } from './state-build.ts';
import { PAIR_PINS_STALE, forgetPlace, markPairPins, touchPair } from './state-pair.ts';
import { refreshPair } from './flow-pair.ts';
import { retryLag } from './flow-pair-lag.ts';
let LAST_PINS_REVISION: string | null = null,
  LAST_SRC_MTIME: string | number | null = null,
  LIGHT_TIMER: ReturnType<typeof setTimeout> | undefined = undefined,
  LIGHT_INFLIGHT: Promise<void> | null = null;
// A real draft edit gets the same protection as opening a document, without sending the draft.
// Coalesce typing into at most one full metadata read per minute on the existing polling clock.
// Focus, restored values and an old edit in a suspended tab must not keep a server busy.
const EDIT_POLL_MS = 60_000;
// Somebody is writing: a save and the build it sets going come in the seconds after the one before. For LIVE_FOR_MS after
// the manuscript or its build moved the light poll goes out every LIVE_MS, so the pages of a document that builds itself
// and the text of a Markdown one come sooner; a tab where nothing moves keeps to LIGHT_MS.
const LIGHT_MS = 5000,
  LIVE_MS = 1500,
  LIVE_FOR_MS = 120_000;
let liveUntil = -Infinity;
let lastDraftInput = -Infinity,
  lastEditPoll = -Infinity;

/** Observe editing, including IME input, in note, reply, suggestion and verdict fields. */
function noteDraftInput(event: Event) {
  if (event.target instanceof HTMLTextAreaElement) lastDraftInput = performance.now();
}

// Single-flight, the same pattern as pollBuild: when visibilitychange, focus and the 5-second timer call this together
// (focus returning at the same moment as a tab switch), /api/meta and loadPins go out once - overlapping calls would
// fire loadPins three times.
function pollLight() {
  // a heavy refresh (including redrawing the list) is never sent while the tab is hidden
  if (document.hidden) return Promise.resolve();
  if (LIGHT_INFLIGHT) return LIGHT_INFLIGHT;
  const now = performance.now();
  const editing = now - lastDraftInput < EDIT_POLL_MS && now - lastEditPoll >= EDIT_POLL_MS;
  LIGHT_INFLIGHT = pollLightOnce(editing).finally(() => {
    LIGHT_INFLIGHT = null;
    restAfter(performance.now() - now);
  });
  return LIGHT_INFLIGHT;
}
// On a thin line the poll itself is the load: the meta of a book is 17 KB, a quarter of 100 kbit/s every five seconds. So
// a poll that was long on its way, with what it had read again, is followed by a rest of REST_SHARE times as long, up to
// LONGEST_REST_MS: the next one goes out before the 15 seconds after which the server stops watching a document nobody asks about
// (docs/handbook/build-sync.md). A lost connection is found out at the usual pace.
const REST_SHARE = 4,
  LONGEST_REST_MS = 7_000;
let restUntil = 0;
/** Note how long a poll took, for the timer's next turn. */
function restAfter(took: number) {
  restUntil = took > 1000 && !POLL_FAILS ? performance.now() + Math.min(took * REST_SHARE, LONGEST_REST_MS) : 0;
}
/** Set the light poll's next turn: LIVE_MS or LIGHT_MS from now, and not before the line has rested. */
function pollLightLater() {
  const now = performance.now();
  LIGHT_TIMER = setTimeout(pollInTurn, Math.max(now < liveUntil ? LIVE_MS : LIGHT_MS, restUntil - now));
}
/** The timer's turn: a poll, and the next turn once it is answered. A poll that somebody else asked for since may have
 * the line resting, and a timer may wake a moment early: then the turn waits for what is left of the rest. A hidden tab
 * polls nothing, so its turns end here (LIGHT_TIMER undefined) until it is seen again (startLightPolling), rather than
 * wake the machine every five seconds of a night. */
function pollInTurn() {
  const left = restUntil - performance.now();
  if (document.hidden) LIGHT_TIMER = undefined;
  else if (left > 0) LIGHT_TIMER = setTimeout(pollInTurn, Math.ceil(left));
  else void pollLight().finally(pollLightLater);
}
// While the tab is hidden the list is never redrawn, but if notifications are on (notifyOn) a light /api/meta?light=1
// call (slow - the browser throttles it anyway) is still made just to surface events as notifications, so a hidden tab
// still gets them. This notification-only branch splits off at the same point as pollLight's document.hidden bailout -
// it never touches the screen.
let NOTIFY_HIDDEN_TIMER: ReturnType<typeof setInterval> | undefined = undefined,
  NOTIFY_HIDDEN_INFLIGHT: Promise<void> | null = null;
const NOTIFY_HIDDEN_INTERVAL_MS = 20000;
function pollHiddenNotify() {
  if (!document.hidden || !pinNotifications().on()) return Promise.resolve();
  if (NOTIFY_HIDDEN_INFLIGHT) return NOTIFY_HIDDEN_INFLIGHT;
  NOTIFY_HIDDEN_INFLIGHT = pollHiddenNotifyOnce().finally(() => {
    NOTIFY_HIDDEN_INFLIGHT = null;
  });
  return NOTIFY_HIDDEN_INFLIGHT;
}
async function pollHiddenNotifyOnce() {
  let meta: PolledMeta;
  try {
    meta = (
      await api('GET /api/meta', {
        query: withDocQuery('?light=1&nopages=1') + pinNotifications().query(),
        what: '알림 확인',
        silent: true,
        wait: API_WAIT.POLL,
      })
    ).data;
  } catch (error) {
    return;
  }
  if (document.hidden) pinNotifications().handle(meta); // if the tab came back while waiting, normal polling has already handled it
}
// If the tab hides while notifications are on, the slow timer is started; it's stopped when the tab returns or
// notifications are turned off (no duplicate polling).
function syncHiddenNotifyTimer() {
  clearInterval(NOTIFY_HIDDEN_TIMER);
  NOTIFY_HIDDEN_TIMER = undefined;
  if (document.hidden && pinNotifications().on()) {
    pollHiddenNotify();
    NOTIFY_HIDDEN_TIMER = setInterval(pollHiddenNotify, NOTIFY_HIDDEN_INTERVAL_MS);
  }
}
// Applies connection and document status only to the visit that sent the request; notifications remain independent of
// document visits. Back after AWAY_MS without an answer (the tab hidden, the device asleep, the connection lost), what
// this poll and the build it may set going say is gathered into one message (platform/notices.ts digestBegin,
// docs/handbook/viewer.md §새 소식); a poll back from that, or one every VERSION_EVERY_MS, asks which Limn the server
// runs (documents/flow-connection.ts checkVersion).
let LIGHT_OK_AT = 0;
const AWAY_MS = 120000;
async function pollLightOnce(editing = false) {
  let meta: PolledMeta;
  const visitDoc = DOC,
    visit = SWITCHSEQ,
    gap = LIGHT_OK_AT ? Date.now() - LIGHT_OK_AT : 0,
    back = gap >= AWAY_MS,
    lost = POLL_FAILS >= 2;
  if (back) digestBegin(awayTitle(gap, lost));
  // The poll is what says the connection is gone, so it never waits on a server that does not answer (API_WAIT): one
  // poll is out at a time, and a poll left waiting would count no failure for as long as the system let it wait.
  try {
    meta = (
      await api('GET /api/meta', {
        query: withDocQuery((editing ? '?light=0' : '?light=1') + '&nopages=1') + pinNotifications().query(),
        what: '상태 확인',
        silent: true,
        wait: API_WAIT.POLL,
      })
    ).data;
  } catch (error) {
    if (back) digestSoon();
    if (visitDoc !== DOC || visit !== SWITCHSEQ) return;
    setPollFails(POLL_FAILS + 1);
    // read out once, as it is lost (rule 1); the pair's switch cannot be pressed from now on
    if (POLL_FAILS === 2) {
      announce(translate('연결 끊김 · 다시 잇는 중'), true);
      refreshPair();
    }
    if (POLL_FAILS >= 2) $('#conn-lost').hidden = false;
    return;
  }
  const was = POLL_FAILS;
  LIGHT_OK_AT = Date.now();
  if (editing) lastEditPoll = performance.now();
  pinNotifications().handle(meta); // browser notifications - independent of the document (handled first even mid document-switch)
  if (visitDoc !== DOC || visit !== SWITCHSEQ) {
    if (back) digestSoon(DIGEST_TAIL_MS);
    return;
  } // a return to the same document is a new visit too
  setPollFails(0);
  if (!$('#conn-lost').hidden) $('#conn-lost').hidden = true; // written again, it would have the status line drawn
  if (was >= 2) refreshPair(); // the connection is back: the pair's switch can be pressed again
  if (back || was > 0 || versionDue()) checkVersion(drawStatus);
  // the connection is back: the pins kept while it was gone are written (offline/flow.ts)
  if (was > 0 && offlineQueue().queued()) void offlineQueue().flush();
  documentWork().readUnreadLines();
  updateStaleBadge(meta);
  updateSyncBadge(meta.sync);
  // A moved pair (the link, the alignment or the lag list: pair_rev), or a link switch this tab made (PAIR_PINS_STALE),
  // moves the pins' pair places: they are read again as for a new pins revision, and again on the next poll if that
  // read does not apply. A lag list whose read failed is read again (retryLag).
  if (noteOtherDocs(meta.docs) || PAIR_PINS_STALE) {
    LAST_PINS_REVISION = null;
    markPairPins(false);
  }
  retryLag();
  // With multiple documents, re-read even if src_sig (per-document src_mtime) changed - another document's manuscript
  // changing shifts that document's pins' lines too.
  const sig = meta.src_sig || meta.src_mtime;
  // A failed or superseded pin refresh has not observed this revision; retry it on the next light poll.
  const needsPins = LAST_PINS_REVISION === null || meta.pins_rev !== LAST_PINS_REVISION || sig !== LAST_SRC_MTIME;
  if (
    (LAST_SRC_MTIME !== null && sig !== LAST_SRC_MTIME) ||
    (BUILD.lastSeq !== null && typeof meta.build_seq === 'number' && meta.build_seq !== BUILD.lastSeq)
  )
    liveUntil = performance.now() + LIVE_FOR_MS;
  if (sig !== LAST_SRC_MTIME || meta.building || (meta.sync && meta.sync.state === SYNC_STATE.UPDATING))
    expectUpdate(sig !== LAST_SRC_MTIME); // its pins' moves wait for its update message
  const applied = !needsPins || (await documentPins().load());
  if (visitDoc !== DOC || visit !== SWITCHSEQ) return;
  // Its source changed since the last read that answered: the Markdown surface reads and draws it again, asked once per
  // change while that read is on its way (MARKDOWN_VIEW.asked), and again on the next poll if it failed
  // (buildMarkdownDoc clears MARKDOWN_VIEW.asked).
  if (
    isMarkdownDoc() &&
    meta.src_mtime !== markdownSurface().reading().mtime &&
    meta.src_mtime !== markdownSurface().reading().asked
  ) {
    markdownSurface().reading().asked = meta.src_mtime;
    markdownSurface().build();
  } else if (isMarkdownDoc()) {
    void markdownSurface().retryParser();
    void markdownSurface().checkTreeImages(); // one rewritten on disk shows without a reload (markdown/flow-image-refresh.ts)
  }
  if (applied) {
    LAST_PINS_REVISION = meta.pins_rev;
    LAST_SRC_MTIME = sig;
  }
  // A build started via curl by another session/agent is also caught through light meta's build.state - the looks
  // at the build only go on during that (or when this tab itself pressed rebuild()).
  if (meta.build && meta.build.state === BUILD_STATE.RUNNING && !BUILD.timer) pollBuild();
  // If build_seq (number of finished builds) differs from what this tab has seen, it means a build started and finished
  // entirely between two light polls, never seen as "running" - the details are fetched to sync up the
  // screen/banner/chip.
  else if (typeof meta.build_seq === 'number' && meta.build_seq !== BUILD.lastSeq) pollBuild();
  if (back) digestSoon(DIGEST_TAIL_MS);
}
// Reflects another document's staleness/in-progress build on its tab, and if that document's build finished in the
// background, says so on the status line with [열기] - a success for NOTICE_MS, a failure once per document until [x], a
// build of it that succeeds or the document on screen - and drops the meta cache (a fresh page when you switch back). A finished build of another document - or a new source of another
// Markdown or text document - is its update: said as that document's update message with [열기]
// (documents/flow-updates.ts checkDocUpdate, docs/handbook/viewer.md §새 소식). Each entry's translation pair is kept as
// it comes; whether any entry's pair_rev moved (a pair appearing or going is a move) is the answer, and a move forgets
// the remembered pair place, counts a pair touch and redraws the pair (documents/flow-pair.ts).
function noteOtherDocs(list: DocEntry[] | undefined) {
  if (!Array.isArray(list) || !list.length) return false;
  let redraw = false,
    pairMoved = false;
  list.forEach((fresh) => {
    const stored = docInfo(fresh.key);
    if (!stored) return;
    if ((stored.pair ? stored.pair.pair_rev : null) !== (fresh.pair ? fresh.pair.pair_rev : null)) pairMoved = true;
    stored.pair = fresh.pair;
    if (stored.stale_build !== fresh.stale_build || stored.building !== fresh.building) {
      stored.stale_build = fresh.stale_build;
      stored.building = fresh.building;
      redraw = true;
    }
    if (stored.n_pages !== fresh.n_pages) {
      stored.n_pages = fresh.n_pages;
      redraw = true;
    }
    const src = stored.src_mtime;
    stored.src_mtime = fresh.src_mtime;
    stored.pages_build = fresh.pages_build;
    if (fresh.key !== DOC && rendersInBrowser(stored.kind) && src !== undefined && src !== fresh.src_mtime)
      checkDocUpdate(fresh.key, {});
    const was = DOC_SEQ.get(fresh.key);
    DOC_SEQ.set(fresh.key, fresh.build_seq);
    if (fresh.key === DOC || was === undefined || was === fresh.build_seq) return;
    META_BY.delete(fresh.key);
    redraw = true;
    if (fresh.last_state === BUILD_STATE.OK) {
      sourceOk(buildFailureSource(fresh.key));
      checkDocUpdate(fresh.key, {});
    } else if (fresh.last_state === BUILD_STATE.OK_ERRORS || fresh.last_state === BUILD_STATE.FAIL)
      lineNote(
        translateTemplate(fresh.last_state === BUILD_STATE.FAIL ? '{name} 빌드 실패' : '{name} 빌드에 LaTeX 오류', {
          name: stored.name,
        }),
        fresh.last_state === BUILD_STATE.FAIL ? NOTICE_KIND.ERR : NOTICE_KIND.WARN,
        { label: '열기', tip: '그 문서로 바꿔 오류를 봅니다', fn: () => switchDoc(fresh.key) },
        { literal: true, source: buildFailureSource(fresh.key) },
      );
  });
  if (redraw) drawDocTabs();
  splitPane().docsNoted(); // the side pane's document may be one that changed (split/flow.ts)
  if (pairMoved) {
    forgetPlace();
    touchPair();
    refreshPair();
  }
  return pairMoved;
}
function startLightPolling() {
  clearTimeout(LIGHT_TIMER);
  pollLightLater();
  document.addEventListener('input', noteDraftInput, true);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      pollLight();
      if (LIGHT_TIMER === undefined) pollLightLater();
    }
    syncHiddenNotifyTimer();
  });
  window.addEventListener('focus', () => pollLight());
  syncHiddenNotifyTimer(); // catches it right away if already hidden at boot (a rare case) and notifications are on
}

// Sets LAST_PINS_REVISION, which this module declares, for another module that changes it (ADR-0042 D1); answers the
// value.
function setLastPinsRevision<Value extends typeof LAST_PINS_REVISION>(value: Value): Value {
  LAST_PINS_REVISION = value;
  return value;
}
// Sets LAST_SRC_MTIME, which this module declares, for another module that changes it (ADR-0042 D1); answers the value.
function setLastSrcMtime<Value extends typeof LAST_SRC_MTIME>(value: Value): Value {
  LAST_SRC_MTIME = value;
  return value;
}
export { pollLight, setLastPinsRevision, setLastSrcMtime, startLightPolling, syncHiddenNotifyTimer };
