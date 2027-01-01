// ------------------------------------------------ Server calls
// Calls the server (JSON in and out) at endpoint, an ApiAnswers key (types/api.d.ts): its method, and its path with
// options.id in place of {id}, followed by options.query as the caller built it ('?a=1&doc=ms', withDocQuery). Returns
// {status, data}, data the endpoint's declared answer, or for a status options.expect lists the endpoint's ApiRefusals
// body (isRefusal tells the two apart); a network failure or an unexpected status >= 400 throws. Unless options.silent it is said first (apiFailed): options.what names the request ('핀 저장'), options.where
// the place (a NOTICE_HOST), options.retry the action a network failure offers, options.save that it was a pin's save.
// options.quietUnreached leaves a failure to reach the server to the caller to say (a refusal is still said).
// options.expect lists the statuses the caller handles itself; options.keepalive lets the request outlive the page;
// options.signal (an AbortSignal) ends it unanswered, as a network failure - also while its body is read. options.wait
// (ms) is the longest it stands still: without a first or a further piece of the answer for that long the request is
// ended and is a network failure like any other (API_WAIT, patience). options.within (ms) is the time it may take as a
// whole, for a request whose caller goes on without it. options.began is called once the server has begun to answer with
// what was asked for: whatever that answer was read from, a request sent then is read later. Its error is keyed by its source - options.source, else its method and URL (which name its pin
// and document) with options.intent, what it asks of a URL several actions share (a pin's edit: 'edit', 'loc',
// 'append', 'append-undo'): a repeat replaces it, and an answer from the same source - the same intent - clears it
// (sourceOk). How long a request waits for a piece of its answer (ms). A server that cannot be reached does not always refuse: on a
// tailnet with no internet behind it the name still resolves and the request goes into the tunnel, and nothing comes
// back for as long as the system lets a connection wait - a minute and more. Everything that tells "cut off" from
// "connected" hangs on a request failing, so a request that only waited would leave the viewer connected and busy: the
// light poll would count no failure, a drag's composer would not open, a save would not end and nothing would reach the
// queue. A request that carries a wait is ended at it and fails as an unreached server does. A thin line is another
// thing: 300 pins are 300 KB, half a minute at 100 kbit/s, and an answer that keeps coming is waited for however long it
// takes - ended at a time for the whole of it, it was asked for again from its first byte, for ever, and a server that
// was answering was called unreachable. POLL: the light poll, and
// the question a send of the queue starts with. READ: a document read that has a stored answer to fall back on
// (offline/flow.ts OFF_READS), or one that holds back the next of its kind (the build poll, the version check). PICK:
// finding a selection's lines. SAVE: a write to a pin, to who comes in or to a pair's link. SEND: a request of the
// queue's send. A document read and a pin's write have theirs without asking (requestApi). A request without one (a
// rebuild, a revision's diff or build) may take as long as the server needs. API_OUT says the last request that ended
// got no answer (or the worker answered this page from its copy because the network did not, offlineAskDown). While it
// stands and a stored answer may serve (offlineMayServe), a document read with a stored answer is answered from it
// without asking: a visit's first reads are made one after another, and each waiting out its own request would draw the
// page a read's wait later, every time. The light poll always asks, and its answer - any answer - takes API_OUT down.
import { at } from './base.ts';
import { html, lucideIcon, setHtml } from './markup.ts';
import { errText, translateTemplate, translate } from './i18n.ts';
import { bannerNote, lineNote, quietNote, sourceOk } from './notices.ts';
import { isRecord, NOTICE_HOST, NOTICE_KIND } from './tables.ts';
import { findMaybe, focusedElement } from './dom.ts';
// The copies kept for reading while cut off (offline/flow.ts): a document read's key, whether a stored answer may
// serve, the stored answer, saying once how old it is, the connection back, a refusal, keeping an answer. Platform knows no
// feature, so this is a seam: js/main.ts registers it once, before boot() runs (no code that runs while the script loads
// sends a request), and api() calls it at the point, with the arguments and in the order it calls the offline code. A
// request before the registration throws, naming the seam.
// endpoint is the request's ApiAnswers key and url the address api() built from it; a stored answer is an earlier answer
// of the network to the same url, which names its endpoint, so it is that endpoint's answer.
interface RequestFallback {
  /** The key a read of url is kept under, null for a request that is not kept. */
  readKey(endpoint: ApiEndpoint, url: string): string | null;
  /** Whether a stored answer may serve a read now (this visit's first reads, or a connection known to be gone). */
  mayServe(): boolean;
  /** The stored answer for url, or null. */
  stashed<Endpoint extends ApiEndpoint>(endpoint: Endpoint, url: string): Promise<StoredAnswer<Endpoint> | null>;
  /** Says once per visit that the screen was read at `at`, before the connection went. */
  staleSaid(at: number): void;
  /** The connection answered again. */
  back(): void;
  /** The server refused endpoint to this person (401, 403) with this body. */
  refused(endpoint: ApiEndpoint, body: unknown): void;
  /** Keeps a read's answer for a later visit with no network. */
  stash<Endpoint extends ApiEndpoint>(
    endpoint: Endpoint,
    url: string,
    data: ApiAnswers[Endpoint],
    status: number,
  ): void;
}
/** An answer kept for a read, with its status and when (ms since the epoch) the network gave it. */
interface StoredAnswer<Endpoint extends ApiEndpoint> {
  data: ApiAnswers[Endpoint];
  status: number;
  at: number;
}
let REQUEST_FALLBACK: RequestFallback | null = null;
// Registers the copies kept for reading while cut off; js/main.ts calls it once.
function setRequestFallback(fallback: RequestFallback) {
  REQUEST_FALLBACK = fallback;
}
// The registered fallback; throws before setRequestFallback() has run.
function requestFallback(): RequestFallback {
  if (!REQUEST_FALLBACK) throw new Error('setRequestFallback() has not run: api() has no copies to fall back on');
  return REQUEST_FALLBACK;
}
const API_WAIT = { POLL: 8000, READ: 8000, PICK: 8000, SAVE: 10000, SEND: 30000, FILE: 30000 };
let API_OUT = false;
// Until when the line is known to be busy with other answers (performance.now()): the last further piece of one that comes
// in pieces, or what a slow file says of the time ahead (hearFile). On a thin line several answers take
// turns, and a small one may stand behind a long one for more than its wait on a connection that is plainly there. An
// answer that came in one piece says nothing of the kind: a server may answer the poll and never this request.
let heardAt = -Infinity;
/** What a server may have sent before an answer just asked for: the files on their way beside it, and its own buffer. */
const AHEAD_BYTES = 512 << 10;
/** Take a file that came to the page - its script, a font, a page's picture, the pin list - as word of the line: one that
 * was long on its way says how long an answer asked for now may stand behind others before its first piece comes, up
 * to the wait for a file. A small one says nothing: a server may answer the poll late and never this request. */
function hearFile(file: PerformanceResourceTiming) {
  const took = file.responseEnd - file.responseStart;
  if (took < 1000 || file.encodedBodySize < 16 << 10) return;
  const ahead = Math.min((AHEAD_BYTES * took) / file.encodedBodySize, API_WAIT.FILE);
  heardAt = Math.max(heardAt, file.responseEnd + ahead);
}
if (window.PerformanceObserver)
  new PerformanceObserver((files) => {
    for (const file of files.getEntries()) if (file instanceof PerformanceResourceTiming) hearFile(file);
  }).observe({ type: 'resource', buffered: true });
/** Forget what was heard of the line: a phone taken out of the pocket, or a network that came back, is on another
 * connection, and the one before it may be dead without a word. */
function forgetLine() {
  heardAt = -Infinity;
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) forgetLine();
});
window.addEventListener('online', forgetLine);
/** How many waits a request that hears nothing itself is given while a long answer keeps arriving. */
const WAITS_BEHIND_OTHERS = 4;
/** What ends a request that stands still. `end` runs once nothing has arrived for `wait` ms: neither a piece of this
 * answer, nor - for up to WAITS_BEHIND_OTHERS waits - a further one of another. `came` is called with every piece,
 * `further` when one had come before it; `over` when the request has ended by itself. */
function patience(wait: number, end: () => void) {
  let pieceAt = performance.now(),
    timer: ReturnType<typeof setTimeout> | undefined = undefined;
  const look = () => {
    const until = Math.min(Math.max(pieceAt, heardAt), pieceAt + wait * (WAITS_BEHIND_OTHERS - 1)) + wait,
      left = until - performance.now();
    if (left > 0) timer = setTimeout(look, left);
    else end();
  };
  timer = setTimeout(look, wait);
  return {
    came(further = false) {
      pieceAt = performance.now();
      if (further) heardAt = pieceAt;
    },
    over() {
      clearTimeout(timer);
    },
  };
}
/** The bytes of an answer read to its end, `came` called as each piece arrives, with whether it is a further one.
 * Rejects as the body does. */
async function readBody(
  body: ReadableStream<Uint8Array<ArrayBuffer>>,
  came: (further: boolean) => void,
): Promise<Blob> {
  const reader = body.getReader(),
    pieces: Uint8Array<ArrayBuffer>[] = [];
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return new Blob(pieces);
    came(pieces.length > 0);
    pieces.push(value);
  }
}
/** What a caller tells api() about a request (the header above says what each field does); expect names statuses of the
 * endpoint's ApiRefusals entry. */
interface RequestOptions<Refused extends number> {
  query?: string;
  body?: unknown;
  what?: string;
  where?: string;
  retry?: () => unknown;
  save?: boolean;
  source?: string;
  intent?: string;
  quietUnreached?: boolean;
  expect?: readonly Refused[];
  keepalive?: boolean;
  signal?: AbortSignal;
  wait?: number;
  within?: number;
  began?: () => void;
  silent?: boolean;
}
/** The statuses endpoint's refusals may be expected with (ApiRefusals), none for an endpoint it does not name. */
type RefusalStatus<Endpoint extends ApiEndpoint> = Endpoint extends keyof ApiRefusals
  ? keyof ApiRefusals[Endpoint] & number
  : never;
/** The body of endpoint's refusal with status Refused. */
type RefusalBody<Endpoint extends ApiEndpoint, Refused> = Endpoint extends keyof ApiRefusals
  ? Refused extends keyof ApiRefusals[Endpoint]
    ? ApiRefusals[Endpoint][Refused]
    : never
  : never;
/** The pin number an endpoint whose path names one ({id}) is called with; null, which a card action may hold, goes out
 * as 'null' and names no pin. */
type PathNumber<Endpoint extends ApiEndpoint> = Endpoint extends `${string}{id}${string}`
  ? { id: number | null }
  : { id?: undefined };
/** Mark stored answers so callers can display an offline copy without treating it as confirmation of a write. */
interface ApiAnswer<Endpoint extends ApiEndpoint, Refused> {
  status: number;
  data: ApiAnswers[Endpoint] | RefusalBody<Endpoint, Refused>;
  cached?: true;
}
// The URL a request to endpoint goes to: the endpoint's path, with id in place of {id}, then the query as the caller
// built it ('?a=1&doc=ms', or '' for none).
function endpointUrl(endpoint: ApiEndpoint, id: number | null | undefined, query: string | undefined) {
  return (
    endpoint
      .slice(endpoint.indexOf(' ') + 1)
      .split('{id}')
      .join(String(id)) + (query || '')
  );
}
// Whether an answer is a refusal's body rather than its endpoint's answer: an object with an `error` field, as every
// refusal that says why has (ErrorBody) and no endpoint's answer the viewer narrows this way has. A POST /api/pick
// that cannot trace a selection answers so with 200, and an expected refusal (options.expect) comes back as an answer.
function isRefusal<Answer>(data: Answer): data is Extract<Answer, { error: string }> {
  return typeof data === 'object' && data !== null && 'error' in data;
}
// The error api() throws for a status >= 400 the caller did not expect: an Error with that status and the parsed body.
function apiError(status: number, data: unknown): ApiError {
  return Object.assign(new Error('HTTP ' + status), { status, data });
}
// Whether a caught value is a refusal api() threw (apiError): an Error with a numeric status. A network failure, an
// ended request and any other throw are not. Pure.
function isApiError(error: unknown): error is ApiError {
  return error instanceof Error && 'status' in error && typeof error.status === 'number';
}
// Whether status is one of the statuses a caller expects (options.expect).
function isExpected(status: number, expect: readonly number[]) {
  return expect.includes(status);
}
/** Return the server's answer or an explicitly marked stored copy. Unexpected failures follow the request options. */
let pendingWrites = 0;
function writingChanges() {
  return pendingWrites > 0;
}
async function api<Endpoint extends ApiEndpoint, Refused extends RefusalStatus<Endpoint> = never>(
  endpoint: Endpoint,
  given: RequestOptions<Refused> & PathNumber<Endpoint>,
): Promise<ApiAnswer<Endpoint, Refused>> {
  const write = endpoint.startsWith('POST ') && !endpoint.startsWith('POST /api/update/');
  if (write) pendingWrites++;
  try {
    return await requestApi<Endpoint, Refused>(endpoint, given);
  } finally {
    if (write) pendingWrites--;
  }
}
async function requestApi<Endpoint extends ApiEndpoint, Refused extends RefusalStatus<Endpoint> = never>(
  endpoint: Endpoint,
  given: RequestOptions<Refused> & PathNumber<Endpoint>,
): Promise<ApiAnswer<Endpoint, Refused>> {
  const url = endpointUrl(endpoint, given.id, given.query),
    method = endpoint.slice(0, endpoint.indexOf(' '));
  const options = {
    ...given,
    source: given.source || method + ' ' + url + (given.intent ? ' ' + given.intent : ''),
  };
  const init: RequestInit & { headers: Record<string, string> } = { method, headers: {} };
  if (options.keepalive) init.keepalive = true;
  if (options.signal) init.signal = options.signal;
  if (options.body !== undefined) {
    init.body = JSON.stringify(options.body);
    init.headers['Content-Type'] = 'application/json';
  }
  const read = !!requestFallback().readKey(endpoint, url);
  if (read && API_OUT && requestFallback().mayServe()) {
    const kept = await requestFallback().stashed(endpoint, url);
    if (kept) {
      requestFallback().staleSaid(kept.at);
      sourceOk(options.source);
      return { status: kept.status, data: kept.data, cached: true };
    }
  }
  const pinWrite = endpoint.startsWith('POST /api/pin'); // POST /api/pin itself and all of /api/pins/{id}
  const wait = options.wait || (read ? API_WAIT.READ : pinWrite ? API_WAIT.SAVE : 0);
  const controller = wait || options.within ? new AbortController() : null,
    end = () => controller?.abort(),
    standing = wait ? patience(wait, end) : null;
  let isGivenUp = false; // its budget ran out: that says nothing of the line
  const giveUp = () => {
      isGivenUp = true;
      end();
    },
    budget = options.within ? setTimeout(giveUp, options.within) : undefined;
  const over = () => {
    standing?.over();
    clearTimeout(budget);
  };
  if (controller) {
    init.signal = controller.signal;
    if (options.signal) {
      if (options.signal.aborted) end();
      else options.signal.addEventListener('abort', end, { once: true });
    }
  } // the caller's signal still ends it
  let response;
  try {
    response = await fetch(at(url), init);
    standing?.came();
  } catch (error) {
    over();
    return apiUnanswered(endpoint, url, options, error, isGivenUp);
  }
  if (response.ok) options.began?.();
  // The network's trust point (docs/adr/0046-viewer-endpoint-answers.md D3): the parsed body is taken as the endpoint's
  // answer - or, for a status options.expect lists, its ApiRefusals body - and is not checked here or by any reader;
  // a body that is not JSON is null. The handler tests hold each declaration to what the real handler answers
  // (src/limn/viewer/tests/test_viewer_types.py: DeclaredEndpointAnswers, DeclaredViewShapes, DeclaredPinShapes,
  // DeclaredPicks). body is any from here to the return below, and only there.
  let body = null;
  try {
    body =
      standing && response.body
        ? JSON.parse(await (await readBody(response.body, standing.came)).text())
        : await response.json();
  } catch (error) {
    over();
    // A body the caller's signal cut off is no answer, not an empty one. Nor is one the wait ran out on, or one the
    // connection was lost in: only a body that came whole fails to parse. By its name: Safari's is a DOMException.
    if (options.signal && options.signal.aborted) throw error;
    if ((controller && controller.signal.aborted) || !(error instanceof Error && error.name === 'SyntaxError'))
      return apiUnanswered(endpoint, url, options, error, isGivenUp);
  }
  over();
  API_OUT = false;
  const status = response.status;
  // the 404 of a whole paper is a refusal too: it is the one answer to who may not see the paper (sw.js NO_PAPER)
  const paperGone = status === 404 && isRecord(body) && body.reason === 'no_such_paper';
  if (status === 401 || status === 403 || paperGone) requestFallback().refused(endpoint, body);
  if (status >= 400 && !isExpected(status, options.expect || [])) {
    if (!options.silent) apiFailed(options, errText(body) || 'HTTP ' + status, false);
    throw apiError(status, body);
  }
  sourceOk(options.source);
  requestFallback().back();
  // a document read the server answered is kept for a later visit with no network; an expected refusal is no
  // document, and its body is the endpoint's ApiRefusals entry
  if (status < 400) requestFallback().stash(endpoint, url, body, status);
  return { status, data: body };
}
// A request that got no answer - refused by the network, or ended at its wait.
// A document read is answered from the last answer stored for it, where there is one and only where that is meant
// (offlineMayServe: this visit's first reads, or a connection known to be gone): a tab opened again with no network is
// drawn from it instead of staying empty. Writes, every other read, and a read that fails while the viewer is
// connected fail.
// One that its caller ended (options.signal) has nobody to answer and nothing to say.
/** Mark a stored answer after network failure just as for an offline read that skipped the network. isGivenUp: the
 * request's budget ran out, which is no word of a lost connection. */
async function apiUnanswered<Endpoint extends ApiEndpoint>(
  endpoint: Endpoint,
  url: string,
  options: RequestOptions<number> & { source: string },
  error: unknown,
  isGivenUp: boolean,
): Promise<ApiAnswer<Endpoint, never>> {
  if (options.signal?.aborted) throw error;
  if (!isGivenUp) API_OUT = true;
  const kept = requestFallback().mayServe() ? await requestFallback().stashed(endpoint, url) : null;
  if (kept) {
    requestFallback().staleSaid(kept.at);
    sourceOk(options.source);
    return { status: kept.status, data: kept.data, cached: true };
  }
  if (!options.silent && !options.quietUnreached) apiFailed(options, translate('서버에 닿지 않습니다'), true);
  throw error;
}
// Says that a request failed ('{what} 실패 — {why}'): on the status line when options.where is NOTICE_HOST.LINE, else
// in a banner at that host (bannerNote), keyed by its source. [다시 시도] (options.retry) only when the server could
// not be reached - a refusal would refuse again.
function apiFailed(
  options: { what?: string; where?: string; retry?: () => void; save?: boolean; source?: string },
  why: string,
  unreachable: boolean,
) {
  const message =
    translateTemplate('{what} 실패', { what: translate(options.what || '요청').replace(/…$/, '') }) + ' — ' + why;
  const act = unreachable && options.retry ? { label: '다시 시도', fn: options.retry } : null,
    source = options.source || '';
  if (options.where === NOTICE_HOST.LINE) lineNote(message, NOTICE_KIND.ERR, act, { source });
  else bannerNote(options.where, message, NOTICE_KIND.ERR, act, { save: !!options.save, source });
}
// Every control writes to the same clipboard. Only the latest attempt can fall back or report a new result.
let latestCopyAttempt: symbol | undefined;

/** Copy text, report the page's latest attempt and answer whether it was copied. A refusal clears that control's
 * previous confirmation. */
async function copyText(text: string, control?: HTMLElement | null): Promise<boolean> {
  const attempt = Symbol();
  latestCopyAttempt = attempt;
  let copied = false;
  try {
    await navigator.clipboard.writeText(text);
    copied = true;
  } catch {
    if (attempt === latestCopyAttempt) copied = copyWithSelection(text);
  }
  if (attempt !== latestCopyAttempt) return copied;
  if (!copied) {
    if (control) clearCopiedMark(control);
    lineNote('클립보드에 복사하지 못했습니다.', NOTICE_KIND.ERR, null, { source: 'clipboard' });
    return false;
  }
  sourceOk('clipboard');
  quietNote(translateTemplate('복사함: {text}', { text: text }));
  if (control?.isConnected) copiedMark(control);
  return true;
}

/** Try the legacy clipboard command when the Clipboard API is unavailable and restore the original focus. The text is
 * selected inside the open modal dialog, if there is one: nothing outside it can be, and Chromium and Firefox then say
 * that they copied and copy nothing. */
function copyWithSelection(text: string) {
  const focused = focusedElement(),
    host = focused?.closest('dialog') || findMaybe(document, 'dialog:modal', HTMLElement) || document.body,
    textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.style.position = 'fixed'; // its focus scrolls nothing
  textarea.style.top = '0';
  host.appendChild(textarea);
  try {
    textarea.select();
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    textarea.remove();
    if (focused && focused !== document.activeElement) focused.focus({ preventScroll: true });
  }
}
const COPIED_MS = 1500; // how long a copy control says it copied
/** Show a check without shrinking the control or changing its name. Another success restarts the timer. */
function copiedMark(control: HTMLElement) {
  if (control._copiedT) clearTimeout(control._copiedT);
  else {
    control._copied = [...control.childNodes];
    control.style.minWidth = Math.ceil(control.getBoundingClientRect().width) + 'px';
  }
  control.classList.add('copied');
  setHtml(control, html`${lucideIcon('check')}<span class="lbl">${translate('복사됨')}</span>`);
  control._copiedT = setTimeout(() => clearCopiedMark(control), COPIED_MS);
}

/** Restore the control's usual contents and width when its confirmation expires or a later copy fails. */
function clearCopiedMark(control: HTMLElement) {
  if (!control._copied) return;
  clearTimeout(control._copiedT);
  control.classList.remove('copied');
  control.replaceChildren(...control._copied);
  control._copied = undefined;
  control._copiedT = undefined;
  control.style.minWidth = '';
}

// Sets API_OUT, which this module declares, for another module that changes it (ADR-0042 D1); answers the value.
function setApiOut<Value extends typeof API_OUT>(value: Value): Value {
  API_OUT = value;
  return value;
}
export {
  writingChanges,
  API_OUT,
  API_WAIT,
  api,
  apiFailed,
  copyText,
  isApiError,
  isRefusal,
  patience,
  readBody,
  setApiOut,
  setRequestFallback,
};
export type { StoredAnswer };
