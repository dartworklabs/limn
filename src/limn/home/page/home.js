// The home page of `limn home`: the list of papers, adding one, and connecting an agent. It is served as it is written
// here (no build step) and types are checked from its JSDoc (tsconfig.home.json).
//
// Korean is the source of every sentence; home_en.json holds the English. A text the server sends, a title, a name or a
// path only ever becomes a text node or an attribute (make), never markup.

// ---------------------------------------------------------------- words

const ENGLISH = document.documentElement.lang === 'en';
/** @type {Map<string, string | {one: string, other: string}>} */
const english = new Map();

/** Fill english from the served table. A page that cannot read it stays Korean. */
async function readWords() {
  if (!ENGLISH) return;
  try {
    const response = await fetch('/home_en.json', { signal: AbortSignal.timeout(10000) });
    for (const [key, entry] of Object.entries(asRecord(await response.json()))) {
      if (typeof entry === 'string') english.set(key, entry);
      else {
        const forms = asRecord(entry);
        english.set(key, { one: asText(forms.one), other: asText(forms.other) });
      }
    }
  } catch {
    english.clear();
  }
}

/**
 * The sentence `key` in the page's language with its {name} places filled. An English entry with two forms is picked by n.
 * @param {string} key the Korean sentence, or reason:<code>
 * @param {Record<string, string | number>} [values]
 * @returns {string}
 */
function say(key, values = {}) {
  const entry = english.get(key);
  const pattern =
    entry === undefined ? key : typeof entry === 'string' ? entry : entry[values.n === 1 ? 'one' : 'other'];
  return pattern.replace(/\{(\w+)\}/g, (place, name) => String(values[name] ?? place));
}

/** Put the page's own Korean text and labels into English, before anything else is drawn. */
function translatePage() {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node instanceof Element) {
      for (const name of ['aria-label', 'placeholder', 'title']) {
        const text = node.getAttribute(name);
        if (text) node.setAttribute(name, say(text));
      }
    } else if (node.nodeValue && !node.parentElement?.closest('[translate=no], script')) {
      const text = node.nodeValue.trim();
      if (text) node.nodeValue = node.nodeValue.replace(text, () => say(text));
    }
  }
}

// ---------------------------------------------------------------- what the server answers

/** An answer that does not have the agreed shape. */
class Malformed extends Error {}

/** @param {unknown} value @returns {Record<string, unknown>} */
function asRecord(value) {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Malformed('not an object');
  return Object.fromEntries(Object.entries(value));
}
/** @param {unknown} value @returns {string} */
function asText(value) {
  if (typeof value !== 'string') throw new Malformed('not a text');
  return value;
}
/** @param {unknown} value @returns {string} the text, or '' for one the server does not know (null) */
function asKnownText(value) {
  return value === null || value === undefined ? '' : asText(value);
}
/** @param {unknown} value @returns {number} */
function asCount(value) {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw new Malformed('not a count');
  return value;
}
/** @param {unknown} value @returns {boolean} */
function asFlag(value) {
  if (typeof value !== 'boolean') throw new Malformed('not true or false');
  return value;
}
/**
 * @template Item
 * @param {unknown} value
 * @param {(entry: Record<string, unknown>) => Item} read
 * @returns {Item[]}
 */
function asList(value, read) {
  if (!Array.isArray(value)) throw new Malformed('not a list');
  return value.map((entry) => read(asRecord(entry)));
}
/**
 * An address of this page's own origin under /p/, the only kind a paper's link or picture may be.
 * @param {unknown} value
 * @returns {string}
 */
function asPaperAddress(value) {
  const address = asText(value);
  if (!/^\/p\/[a-z0-9-]{1,40}\/[^\\]*$/.test(address)) throw new Malformed('not a paper address');
  return address;
}

/** Why something went wrong: the server's Korean sentence and its stable code. Either may be ''. */
class Trouble {
  /** @param {string} korean @param {string} code */
  constructor(korean, code) {
    this.korean = korean;
    this.code = code;
  }
  /** @param {Record<string, unknown>} body a part of an answer with error and reason */
  static read(body) {
    return new Trouble(asKnownText(body.error), asKnownText(body.reason));
  }
  /**
   * The sentence to show: the server's in Korean, this page's by the code in English; `otherwise` when there is none.
   * @param {string} otherwise an already translated sentence
   */
  sentence(otherwise) {
    if (!ENGLISH) return this.korean || otherwise;
    const key = 'reason:' + this.code;
    return english.has(key) ? say(key) : otherwise;
  }
}

/** A paper whose first PDF is not there yet, on step 0, 1 or 2 of three. */
class Connecting {
  /** @param {number} step */
  constructor(step) {
    this.step = step;
  }
}
/** A paper that could not be connected. */
class Failed {
  /** @param {Trouble} trouble */
  constructor(trouble) {
    this.trouble = trouble;
  }
}
/** A paper whose server died too often and waits for a person. */
class Stopped {
  /** @param {Trouble} trouble */
  constructor(trouble) {
    this.stoppedBy = trouble;
  }
}
/** A paper that opens. */
class Ready {
  /** @param {Record<string, unknown>} entry */
  constructor(entry) {
    this.answering = asFlag(entry.answering);
    this.starting = asFlag(entry.starting);
    this.building = asFlag(entry.building);
    this.stale = asFlag(entry.stale);
    const sync = entry.sync === null || entry.sync === undefined ? null : asRecord(entry.sync);
    this.sync = sync && { trouble: Trouble.read(sync), diverged: asFlag(sync.diverged) };
  }
}

const STEP_NAMES = ['fetch', 'build', 'link'];

/** @param {Record<string, unknown>} entry @returns {Connecting | Failed | Stopped | Ready} */
function readCondition(entry) {
  const stored = asText(entry.state);
  if (!['connecting', 'failed', 'ready'].includes(stored)) throw new Malformed('unknown state');
  if (stored === 'failed') return new Failed(Trouble.read(entry));
  if (asFlag(entry.stopped)) return new Stopped(Trouble.read(entry));
  const step = asKnownText(entry.step);
  if (stored === 'connecting' || step) return new Connecting(Math.max(0, STEP_NAMES.indexOf(step)));
  return new Ready(entry);
}

/** The folders that hold a file, the nearest first and '.' for all of it last. @param {string} path */
function foldersAbove(path) {
  const names = path.split('/').slice(0, -1);
  return [...names.map((_, n) => names.slice(0, names.length - n).join('/')), '.'];
}

/** The end of a folder's path, which tells it from the others. @param {string} folder */
function endOf(folder) {
  const names = folder.split('/').filter(Boolean);
  return names.length > 3 ? '…/' + names.slice(-2).join('/') : folder;
}

/** One line of the list. */
class Paper {
  /** @param {Record<string, unknown>} entry */
  constructor(entry) {
    this.id = asText(entry.id);
    this.address = asPaperAddress(entry.url);
    this.local = asText(entry.source) === 'folder';
    this.place = asKnownText(this.local ? entry.folder : entry.repository);
    this.title = asKnownText(entry.title) || this.place || asText(entry.main);
    this.folders = foldersAbove(asText(entry.main));
    this.buildRoot = asKnownText(entry.build_root); // '' for one whose documents each have their own
    this.condition = readCondition(entry);
    this.updated = asKnownText(entry.updated);
    this.by = asKnownText(entry.by);
    this.review = asCount(entry.review);
    this.open = asCount(entry.open);
    this.cover = entry.cover === null || entry.cover === undefined ? '' : asPaperAddress(entry.cover);
    const can = asRecord(entry.can);
    this.may = {
      retry: asFlag(can.retry),
      restart: asFlag(can.restart),
      refetch: asFlag(can.refetch),
      remove: asFlag(can.remove),
    };
  }
}

/** Who is here and what this server lets them do. */
class Home {
  /** @param {Record<string, unknown>} body */
  constructor(body) {
    const me = asRecord(body.me),
      can = asRecord(body.can),
      sources = asRecord(body.sources),
      backup = asRecord(body.backup);
    const picture = asKnownText(me.picture);
    this.utcOffset = typeof body.utc_offset === 'number' ? body.utc_offset : null;
    this.login = asText(me.login);
    this.name = asKnownText(me.name) || this.login;
    this.role = asText(me.role);
    this.picture = picture.startsWith('https://') ? picture : '';
    this.may = { add: asFlag(can.add), access: asFlag(can.access), connect: asFlag(can.connect) };
    this.sources = { github: asFlag(sources.github), folders: asFlag(sources.folders) };
    this.backup = {
      at: asKnownText(backup.at),
      trouble: backup.error ? Trouble.read(backup) : null,
      sameDisk: asFlag(backup.same_disk),
    };
  }
}

/** The body of a request that worked. */
class Answer {
  /** @param {Record<string, unknown>} body */
  constructor(body) {
    this.body = body;
  }
}
/** A request the server turned down. */
class Refused {
  /** @param {number} code @param {Trouble} trouble */
  constructor(code, trouble) {
    this.httpCode = code;
    this.trouble = trouble;
  }
}
/** A request nobody answered, or not in words this page knows: no network, the server away, a proxy's own page. */
class Lost {
  unanswered = true;
}

/**
 * Ask the server: a GET, or a POST of `body` as JSON. It never throws for an answer or the lack of one.
 * @param {string} path
 * @param {object} [body]
 * @returns {Promise<Answer | Refused | Lost>}
 */
async function ask(path, body) {
  try {
    const response = await fetch(path, {
      signal: AbortSignal.timeout(30000),
      cache: 'no-store',
      ...(body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    });
    const typed = (response.headers.get('Content-Type') || '').startsWith('application/json');
    if (!response.ok && !typed)
      return response.status < 500 ? new Refused(response.status, new Trouble('', '')) : new Lost();
    const answer = asRecord(await response.json());
    return response.ok ? new Answer(answer) : new Refused(response.status, Trouble.read(answer));
  } catch {
    return new Lost();
  }
}

/** @param {number} ms */
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

/** What to say of a request that did not work. @param {Refused | Lost} outcome */
function failure(outcome) {
  return outcome instanceof Lost
    ? say('서버에 연결하지 못했습니다. 잠시 뒤 다시 시도하세요.')
    : outcome.trouble.sentence(say('요청을 처리하지 못했습니다. 잠시 뒤 다시 시도하세요.'));
}

// ---------------------------------------------------------------- the page's elements

/**
 * The element with this id, of this class; a page without it is broken and throws.
 * @template {Element} Kind
 * @param {string} id
 * @param {new () => Kind} kind
 * @returns {Kind}
 */
function part(id, kind) {
  const found = document.getElementById(id);
  if (!(found instanceof kind)) throw new Error('no #' + id);
  return found;
}
/** @param {string} id */
const box = (id) => part(id, HTMLElement);
/** @param {string} id */
const button = (id) => part(id, HTMLButtonElement);
/** @param {string} id */
const field = (id) => part(id, HTMLInputElement);
/** @param {string} id */
const dialog = (id) => part(id, HTMLDialogElement);

/**
 * An element with attributes, listeners (a function under its event's name) and children. A string child is text.
 * @template {keyof HTMLElementTagNameMap} Tag
 * @param {Tag} tag
 * @param {Record<string, string | boolean | ((event: Event) => void)>} given true sets an empty attribute, false none
 * @param {...(Node | string | null)} children null is left out
 * @returns {HTMLElementTagNameMap[Tag]}
 */
function make(tag, given, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(given)) {
    if (typeof value === 'function') element.addEventListener(name, value);
    else if (value !== false) element.setAttribute(name, value === true ? '' : value);
  }
  element.append(...children.filter((child) => child !== null));
  return element;
}

/** One of the page's icons (the sprite in index.html). @param {string} name */
function icon(name) {
  const space = 'http://www.w3.org/2000/svg';
  const picture = document.createElementNS(space, 'svg'),
    use = document.createElementNS(space, 'use');
  picture.setAttribute('class', 'ic');
  picture.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '#i-' + name);
  picture.append(use);
  return picture;
}

/**
 * Redraw and leave the keyboard where it was: when `draw` takes the focused control away, its successor with the same
 * data-key gets the focus, or `otherwise` when there is none.
 * @param {() => void} draw
 * @param {HTMLElement} otherwise
 */
function keepFocus(draw, otherwise) {
  const before = document.activeElement;
  const key = before instanceof HTMLElement ? before.dataset.key : undefined;
  draw();
  if (!key || document.activeElement === before) return;
  const after = document.querySelector(`[data-key="${CSS.escape(key)}"]`);
  const target = after instanceof HTMLElement && !after.matches(':disabled') ? after : otherwise;
  target.focus({ preventScroll: true });
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let toastTimer;
/** Show a short message over the page, inside the open dialog if there is one, for it alone is heard then. @param {string} text */
function toast(text) {
  const open = [...document.querySelectorAll('dialog[open]')].at(-1);
  const place = open?.querySelector('.toast') ?? box('toast');
  clearTimeout(toastTimer);
  for (const old of document.querySelectorAll('.toast')) old.textContent = '';
  place.textContent = text;
  toastTimer = setTimeout(() => (place.textContent = ''), 5000);
}

/**
 * Ask before something that cannot be taken back, or that needs a choice made first.
 * @param {string} title @param {string} text @param {string} action @param {Node | null} [choices]
 */
function confirmed(title, text, action, choices = null) {
  const sheet = dialog('ask');
  box('ask-choices').replaceChildren(...(choices ? [choices] : []));
  button('ask-yes').className = choices ? 'strong' : 'danger';
  box('ask-title').textContent = title;
  box('ask-text').textContent = text;
  button('ask-yes').textContent = action;
  sheet.returnValue = '';
  sheet.showModal();
  button('ask-no').focus();
  return new Promise((/** @type {(yes: boolean) => void} */ done) => {
    sheet.addEventListener('close', () => done(sheet.returnValue === 'yes'), { once: true });
  });
}

// One panel under a button is open at a time: the account's, or a paper's.
/** @type {{opener: HTMLElement, panel: HTMLElement} | null} */
let opened = null;
/** Close the open panel. @param {boolean} [back] give the focus back to its button */
function closePanel(back = false) {
  if (!opened) return;
  const { opener, panel } = opened;
  opened = null;
  panel.hidden = true;
  opener.setAttribute('aria-expanded', 'false');
  if (back) opener.focus();
  drawList(); // a line left alone while its panel was open
}
/** Open the panel, or close it when it is open. @param {HTMLElement} opener @param {HTMLElement} panel */
function togglePanel(opener, panel) {
  const again = opened?.panel === panel;
  closePanel(again);
  if (again) return;
  opened = { opener, panel };
  panel.hidden = false;
  opener.setAttribute('aria-expanded', 'true');
  panel.querySelector('button')?.focus();
}
document.addEventListener('pointerdown', (event) => {
  if (!opened || !(event.target instanceof Node)) return;
  if (!opened.panel.contains(event.target) && !opened.opener.contains(event.target)) closePanel();
});
document.addEventListener('focusin', (event) => {
  if (!opened || !(event.target instanceof Node)) return;
  if (!opened.panel.contains(event.target) && !opened.opener.contains(event.target)) closePanel();
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && opened) closePanel(true);
});

// ---------------------------------------------------------------- times

const DAY = 24 * 60 * 60000;
/**
 * The moment of a stamp, which is written in the server's time.
 * @param {string} stamp 'YYYY-MM-DD HH:MM:SS' @returns {Date | null}
 */
function dateOf(stamp) {
  const found = /^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)/.exec(stamp);
  if (!found) return null;
  const [year, month, day, hour, minute] = [+found[1], +found[2] - 1, +found[3], +found[4], +found[5]];
  const ahead = home ? home.utcOffset : null;
  return ahead === null
    ? new Date(year, month, day, hour, minute)
    : new Date(Date.UTC(year, month, day, hour, minute - ahead));
}
/** How many midnights ago a time was. @param {Date} date */
function daysAgo(date) {
  const now = new Date();
  const start = (/** @type {Date} */ day) => new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime();
  return Math.round((start(now) - start(date)) / DAY);
}
/** '12월 28일', with the year when it is another. @param {Date} date */
function dayName(date) {
  const other = date.getFullYear() !== new Date().getFullYear();
  return new Intl.DateTimeFormat(ENGLISH ? 'en' : 'ko', {
    month: 'short',
    day: 'numeric',
    ...(other && { year: 'numeric' }),
  }).format(date);
}
/** How long ago: '12분 전', '어제', '12월 28일'. @param {string} stamp */
function ago(stamp) {
  const date = dateOf(stamp);
  if (!date) return '';
  const minutes = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000));
  if (minutes < 1) return say('방금');
  if (minutes < 60) return say('{n}분 전', { n: minutes });
  const days = daysAgo(date);
  if (days < 1) return say('{n}시간 전', { n: Math.floor(minutes / 60) });
  return days === 1 ? say('어제') : dayName(date);
}
/** A time of day on its day: '오늘 03:00'. @param {string} stamp */
function atTime(stamp) {
  const date = dateOf(stamp);
  if (!date) return '';
  const two = (/** @type {number} */ n) => String(n).padStart(2, '0'),
    time = two(date.getHours()) + ':' + two(date.getMinutes()),
    days = daysAgo(date);
  if (days === 0) return say('오늘 {time}', { time });
  return days === 1 ? say('어제 {time}', { time }) : dayName(date) + ' ' + time;
}

// ---------------------------------------------------------------- the list

/** @type {Home | null} */
let home = null;
/** @type {Paper[] | null} */
let papers = null;
let onlyReview = false;
/** What is being asked of a paper now, as <id>/<action>, so that it is not asked twice. @type {Set<string>} */
const asking = new Set();
/** The lines on the screen and what each was drawn from. @type {Map<string, {line: HTMLElement, drawnFrom: string}>} */
const lines = new Map();

/** A page drawn small, for a paper with no picture of its first page yet. */
function drawnCover() {
  const cover = make('span', { class: 'cover drawn', 'aria-hidden': 'true' });
  for (let n = 0; n < 14; n++) cover.append(make('i', {}));
  return cover;
}
/** @param {Paper} paper */
function coverOf(paper) {
  if (!paper.cover) return drawnCover();
  const picture = make('img', { src: paper.cover, alt: '', loading: 'lazy', decoding: 'async' });
  const cover = make('span', { class: 'cover' }, picture);
  picture.addEventListener('error', () => cover.replaceWith(drawnCover()), { once: true });
  return cover;
}

/** The three steps of connecting a paper. @param {Paper} paper @param {number} current */
function stepsOf(paper, current) {
  const names = [
    paper.local ? say('폴더 읽기') : say('저장소 가져오기'),
    say('PDF 만들기'),
    say('문장과 원고 줄 연결'),
  ];
  return make(
    'ol',
    { class: 'steps' },
    ...names.map((name, at) =>
      make(
        'li',
        {
          class: at < current ? 'done' : at === current ? 'now' : '',
          ...(at === current && { 'aria-current': 'step' }),
        },
        at < current ? icon('check') : null,
        make('span', {}, name, at < current ? make('span', { class: 'unseen' }, ' ' + say('끝남')) : null),
      ),
    ),
  );
}

/** A warning line. @param {string} text */
const warning = (text) => make('p', { class: 'note bad' }, icon('triangle-alert'), make('span', {}, text));

/** @typedef {'retry' | 'restart' | 'refetch' | 'remove'} PaperAction */

/**
 * A button that asks the server to do something to a paper.
 * @param {Paper} paper @param {PaperAction} action @param {string} name @param {boolean} [strong]
 */
function actionButton(paper, action, name, strong = false) {
  const key = paper.id + '/' + action;
  return make(
    'button',
    {
      class: strong ? 'strong' : '',
      'data-key': key,
      disabled: asking.has(key),
      click: () => void (action === 'remove' ? removePaper(paper) : actOn(paper, action)),
    },
    name,
  );
}

/** What a paper's line says under its title, and the buttons it offers there. @param {Paper} paper */
function newsOf(paper) {
  const condition = paper.condition,
    notes = make('div', { class: 'notes' }),
    actions = make('div', { class: 'act-row' });
  if (condition instanceof Connecting) notes.append(stepsOf(paper, condition.step));
  else if (condition instanceof Failed) {
    notes.append(warning(condition.trouble.sentence(say('논문을 연결하지 못했습니다.'))));
    if (paper.may.retry) actions.append(actionButton(paper, 'retry', say('다시 시도'), true));
    const folder = folderButton(paper);
    if (folder) actions.append(folder);
    if (paper.may.remove) actions.append(actionButton(paper, 'remove', say('빼기')));
  } else if (condition instanceof Stopped) {
    notes.append(warning(condition.stoppedBy.sentence(say('이 논문의 서버가 멈췄습니다.'))));
    if (paper.may.restart) actions.append(actionButton(paper, 'restart', say('다시 시작'), true));
  } else {
    if (condition.starting) notes.append(make('p', { class: 'note' }, say('논문을 여는 중입니다')));
    else if (!condition.answering) notes.append(warning(say('지금 불러오지 못했습니다')));
    if (condition.building) notes.append(make('p', { class: 'note' }, say('PDF를 만들고 있습니다')));
    if (condition.stale) notes.append(warning(say('PDF를 만들지 못해 이전 PDF를 보여 줍니다')));
    if (condition.sync) {
      notes.append(warning(condition.sync.trouble.sentence(say('새 내용을 가져오지 못하고 있습니다.'))));
      if (condition.sync.diverged && paper.may.refetch)
        actions.append(actionButton(paper, 'refetch', say('다시 받기'), true));
    }
    if (!condition.answering && !condition.starting && paper.may.restart)
      actions.append(actionButton(paper, 'restart', say('다시 시작'), true));
  }
  return [notes, actions.childElementCount ? actions : null];
}

/** The numbers at a line's end. @param {Paper} paper */
function countsOf(paper) {
  if (!(paper.condition instanceof Ready) || !paper.condition.answering) return null;
  return make(
    'div',
    { class: 'counts' },
    paper.review ? make('b', {}, say('확인할 것 {n}', { n: paper.review })) : null,
    paper.open
      ? make('span', {}, say('열린 핀 {n}', { n: paper.open }))
      : paper.review
        ? null
        : make('span', {}, say('열린 핀 없음')),
  );
}

/** The ... button of a line with [빼기] under it; null for one that shows it already or may not. @param {Paper} paper */
function moreOf(paper) {
  if (!paper.may.remove || paper.condition instanceof Failed) return null;
  const panel = make('div', { class: 'panel', hidden: true }, actionButton(paper, 'remove', say('빼기')));
  const opener = make(
    'button',
    {
      class: 'square',
      'data-key': paper.id + '/more',
      'aria-label': say('{title} 더 보기', { title: paper.title }),
      'aria-expanded': 'false',
      click: () => togglePanel(opener, panel),
    },
    icon('ellipsis'),
  );
  return make('div', { class: 'drop' }, opener, panel);
}

/** A paper's line. @param {Paper} paper */
function drawLine(paper) {
  const opens = paper.condition instanceof Ready;
  const when = [ago(paper.updated), paper.by].filter(Boolean).join(' · ');
  return make(
    'li',
    { class: opens ? 'row opens' : 'row', 'data-paper': paper.id },
    coverOf(paper),
    make(
      'div',
      {},
      make(
        'h2',
        { class: 'row-title', translate: 'no' },
        opens ? make('a', { href: paper.address, 'data-key': paper.id + '/open' }, paper.title) : paper.title,
      ),
      make(
        'div',
        { class: 'meta', translate: 'no' },
        make(
          'span',
          { title: paper.local && paper.place },
          icon(paper.local ? 'folder' : 'git-branch'),
          make('span', {}, paper.local ? endOf(paper.place) : paper.place),
        ),
        when ? make('time', { title: paper.updated }, when) : null,
      ),
      ...newsOf(paper),
    ),
    countsOf(paper),
    moreOf(paper),
  );
}

/** The papers the filter and the search leave, in the server's order. */
function shownPapers() {
  const query = field('find').value.normalize('NFC').trim().toLowerCase();
  return (papers ?? []).filter(
    (paper) =>
      (!onlyReview || paper.review > 0) &&
      (paper.title + '\n' + paper.place).normalize('NFC').toLowerCase().includes(query),
  );
}

/** What stands in the list's place when no line does. @param {number} shown */
function drawBlank(shown) {
  const blank = box('blank'),
    first = papers !== null && papers.length === 0;
  blank.hidden = shown > 0;
  blank.classList.toggle('first', first);
  if (shown) return;
  if (papers === null) blank.replaceChildren(make('p', {}, say('논문을 불러오고 있습니다.')));
  else if (!first)
    blank.replaceChildren(
      make('p', {}, field('find').value.trim() ? say('찾는 논문이 없습니다.') : say('확인할 것이 없습니다.')),
    );
  else if (home?.may.add)
    blank.replaceChildren(
      make('h2', {}, say('아직 논문이 없습니다')),
      make('p', {}, say('저장소나 폴더의 원고를 연결하면 여기에서 함께 검토할 수 있습니다.')),
      make('button', { class: 'primary', 'data-key': 'blank/add', click: openAdd }, icon('plus'), say('논문 추가')),
    );
  else
    blank.replaceChildren(
      make('h2', {}, say('아직 논문이 없습니다')),
      make('p', {}, say('이 서버의 소유자나 편집 권한이 있는 사람에게 논문을 추가해 달라고 하세요.')),
    );
}

/** Bring the list to what is known now. A line that says the same as before is left as it is. */
function drawList() {
  const shown = shownPapers(),
    list = box('list'),
    waiting = (papers ?? []).reduce((sum, paper) => sum + paper.review, 0);
  box('tools').hidden = !papers?.length;
  button('add-open').hidden = !home?.may.add || papers?.length === 0;
  box('review-count').textContent = waiting ? String(waiting) : '';
  for (const choice of box('filter').querySelectorAll('button'))
    choice.setAttribute('aria-pressed', String((choice.dataset.filter === 'review') === onlyReview));
  keepFocus(() => {
    drawBlank(shown.length);
    for (const [id, { line }] of lines)
      if (!shown.some((paper) => paper.id === id)) {
        line.remove();
        lines.delete(id);
      }
    shown.forEach((paper, at) => {
      const drawnFrom = JSON.stringify([
        paper,
        ago(paper.updated),
        [...asking].filter((key) => key.startsWith(paper.id + '/')),
      ]);
      const condition = paper.condition.constructor.name;
      const old = lines.get(paper.id);
      let line = old?.line;
      if (!line || (old?.drawnFrom !== condition + drawnFrom && !(opened && line.contains(opened.panel)))) {
        const fresh = drawLine(paper);
        line?.replaceWith(fresh);
        line = fresh;
        lines.set(paper.id, { line, drawnFrom: condition + drawnFrom });
      }
      if (list.children[at] !== line) list.insertBefore(line, list.children[at] ?? null);
    });
    list.classList.toggle('menus', !!list.querySelector('.drop'));
  }, box('home-title'));
}

/** The line about the backup. */
function drawBackup() {
  const foot = box('backup');
  foot.hidden = !home;
  if (!home) return;
  const { at, trouble, sameDisk } = home.backup;
  const said = [];
  if (trouble) {
    said.push(make('p', { class: 'bad' }, trouble.sentence(say('핀을 백업하지 못했습니다.'))));
    if (at) said.push(make('p', {}, say('마지막 핀 백업 {when}', { when: atTime(at) })));
  } else
    said.push(make('p', {}, at ? say('핀 백업 {when}', { when: atTime(at) }) : say('핀을 아직 백업하지 않았습니다.')));
  if (sameDisk) said.push(make('p', {}, say('백업이 같은 디스크에 있어 디스크 고장에는 대비하지 못합니다.')));
  const mark = trouble ? make('span', { class: 'bad' }, icon('triangle-alert')) : at ? icon('circle-check') : null;
  foot.replaceChildren(...(mark ? [mark] : []), make('div', {}, ...said));
}

/** A role in the page's language. @param {string} role */
function roleName(role) {
  const names = new Map([
    ['owner', say('소유자')],
    ['editor', say('편집')],
    ['viewer', say('보기 전용')],
    ['agent', say('에이전트')],
  ]);
  return names.get(role) ?? role;
}

/** A person's picture, or the first letter of their name. @param {string} picture @param {string} name */
function faceOf(picture, name) {
  const letter = make(
    'span',
    { class: 'face', 'aria-hidden': 'true', translate: 'no' },
    [...name][0]?.toUpperCase() ?? '',
  );
  if (!picture) return letter;
  const image = make('img', { src: picture, alt: '', referrerpolicy: 'no-referrer' });
  const face = make('span', { class: 'face', 'aria-hidden': 'true' }, image);
  image.addEventListener('error', () => face.replaceWith(letter), { once: true });
  return face;
}

/** The bar's buttons and the account panel. */
function drawAccount() {
  if (!home) return;
  button('connect-open').hidden = !home.may.connect;
  button('account-open').hidden = false;
  const drawn = home.picture + '\n' + home.name;
  if (button('account-open').dataset.drawn !== drawn) {
    button('account-open').dataset.drawn = drawn;
    button('account-open').replaceChildren(faceOf(home.picture, home.name));
  }
  box('account-name').textContent = home.name;
  box('account-login').textContent = home.login === home.name ? '' : home.login;
  box('account-role').textContent = roleName(home.role);
  const paper = papers?.find((one) => one.condition instanceof Ready && one.condition.answering);
  const link = part('access', HTMLAnchorElement);
  link.hidden = !home.may.access || !paper;
  if (paper) link.href = paper.address + '#access';
  box('access-none').hidden = !home.may.access || !!paper;
}

/** The page for someone the server does not let in. @param {Refused} refused */
function drawRefused(refused) {
  for (const open of document.querySelectorAll('dialog')) open.close();
  closePanel();
  home = papers = null;
  const unknown = refused.httpCode === 401;
  box('refused-title').textContent = unknown ? say('누구인지 확인할 수 없습니다') : say('이 서버에 들어올 수 없습니다');
  box('refused-text').textContent = refused.trouble.sentence(
    unknown ? say('로그인한 뒤 다시 여세요.') : say('이 서버의 소유자에게 명단에 넣어 달라고 하세요.'),
  );
  button('connect-open').hidden = button('account-open').hidden = true;
  if (box('refused').hidden) {
    box('refused').hidden = false;
    box('home').hidden = true;
    box('refused-title').focus();
  }
}

// ---------------------------------------------------------------- keeping up with the server

/** @type {ReturnType<typeof setTimeout> | undefined} */
let refreshTimer;
let reading = false;
let readAgain = false;
let lost = false;
let homeReadAt = -Infinity;

/** How long until the next look, in ms: soon while something is on its way. */
function nextLook() {
  if (addWatches()) return 2000;
  const moving = papers?.some(
    ({ condition }) => condition instanceof Connecting || (condition instanceof Ready && condition.building),
  );
  return lost || moving ? 5000 : 30000;
}

/** Read the list, and now and then the rest, and draw them. One reading runs at a time; a call during one asks for another. */
async function refresh() {
  clearTimeout(refreshTimer);
  if (reading) {
    readAgain = true;
    return;
  }
  reading = true;
  const wantsHome = !home || performance.now() - homeReadAt > 25000;
  const [about, list] = await Promise.all([wantsHome ? ask('/api/home') : null, ask('/api/papers')]);
  reading = false;
  const no = [about, list].find((one) => one instanceof Refused && (one.httpCode === 401 || one.httpCode === 403));
  if (no instanceof Refused) drawRefused(no);
  else take(about, list);
  if (readAgain) {
    readAgain = false;
    return refresh();
  }
  clearTimeout(refreshTimer);
  if (!document.hidden) refreshTimer = setTimeout(refresh, nextLook());
}

/** Keep what was read and draw it; what could not be read stays as it was. @param {Answer | Refused | Lost | null} about @param {Answer | Refused | Lost} list */
function take(about, list) {
  const first = papers === null;
  lost = !(list instanceof Answer) || (about !== null && !(about instanceof Answer));
  try {
    if (about instanceof Answer) {
      home = new Home(about.body);
      homeReadAt = performance.now();
    }
    if (list instanceof Answer) papers = asList(list.body.papers, (entry) => new Paper(entry));
  } catch (problem) {
    if (!(problem instanceof Malformed)) throw problem;
    lost = true;
  }
  const line = lost ? say('서버에 연결하지 못했습니다. 다시 연결하고 있습니다.') : '';
  if (box('link-state').textContent !== line) box('link-state').textContent = line;
  box('refused').hidden = true;
  box('home').hidden = false;
  drawList();
  drawAccount();
  drawBackup();
  drawProgress();
  if (first && papers) box('list-state').textContent = say('논문 {n}편', { n: papers.length });
}

/**
 * Ask for something to be done to a paper.
 * @param {Paper} paper @param {PaperAction} action @param {Record<string, unknown>} [more] what the request says besides
 */
async function actOn(paper, action, more = {}) {
  const key = paper.id + '/' + action;
  if (asking.has(key)) return;
  asking.add(key);
  drawList();
  const outcome = await ask(`/api/papers/${encodeURIComponent(paper.id)}/${action}`, more);
  asking.delete(key);
  if (!(outcome instanceof Answer)) toast(failure(outcome));
  await refresh();
}

/** Build a paper from another folder, which the person chooses among those that hold it. @param {Paper} paper */
async function chooseFolder(paper) {
  let chosen = paper.buildRoot;
  const choices = make('div', { class: 'box', role: 'radiogroup', 'aria-labelledby': 'ask-title' });
  for (const folder of paper.folders)
    choices.append(
      option('root', folder, folder === '.' ? say('전체') : folder, '', '', folder === chosen, false, () => {
        chosen = folder;
      }),
    );
  const yes = await confirmed(
    say('어느 폴더로 PDF를 만들까요?'),
    say('원고가 읽는 그림과 파일을 모두 담은 폴더를 고르세요. 넓게 고르면 만들 때마다 더 많은 파일을 복사합니다.'),
    say('이 폴더로 다시 시도'),
    choices,
  );
  if (yes) await actOn(paper, 'retry', { build_root: chosen });
}

/** The button that offers another folder where the PDF did not build and there is one; null elsewhere. @param {Paper} paper */
function folderButton(paper) {
  const { condition } = paper,
    unbuilt = condition instanceof Failed && condition.trouble.code === 'build_failed';
  if (!unbuilt || !paper.may.retry || !paper.buildRoot || paper.folders.length < 2) return null;
  return make(
    'button',
    { 'data-key': paper.id + '/folder', click: () => void chooseFolder(paper) },
    say('빌드 폴더 바꾸기'),
  );
}

/** Take a paper off the list, once the person has said so. @param {Paper} paper */
async function removePaper(paper) {
  closePanel(true); // the focus comes back to its button when the question is closed
  const yes = await confirmed(
    say('이 논문을 목록에서 뺄까요?'),
    say('“{title}”의 핀은 지우지 않습니다. 같은 원고를 다시 추가하면 핀도 함께 돌아옵니다.', { title: paper.title }),
    say('빼기'),
  );
  if (yes) await actOn(paper, 'remove');
}

// ---------------------------------------------------------------- adding a paper

/** A repository or a folder to choose from. */
class Place {
  /** @param {string} key what the server calls it @param {string} name @param {string} note */
  constructor(key, name, note) {
    this.key = key;
    this.name = name;
    this.note = note;
  }
}
/** A manuscript file of the chosen place. */
class Manuscript {
  /** @param {Record<string, unknown>} entry */
  constructor(entry) {
    this.main = asText(entry.main);
    this.title = asKnownText(entry.title);
    this.added = asKnownText(entry.added) !== '';
    this.former = asKnownText(entry.former) !== '';
  }
}

/** What the add screen holds; a fresh one for every opening, so a late answer finds its own gone. */
class Adding {
  /** @param {boolean} fromFolder */
  constructor(fromFolder) {
    this.fromFolder = fromFolder;
    /** @type {Place[] | null} */
    this.places = null;
    /** @type {Trouble[]} */
    this.problems = [];
    /** @type {Map<string, Manuscript[]>} the manuscripts of each folder */
    this.inFolders = new Map();
    this.chosen = '';
    /** @type {Manuscript[] | null} null while they are looked for */
    this.manuscripts = null;
    this.mayType = false;
    this.main = '';
    this.sending = false;
    /** why the places, or the manuscripts, could not be read */
    this.placesTrouble = '';
    this.mainsTrouble = '';
  }
}
/** @type {Adding | null} */
let adding = null;
/** The paper the add screen waits for, once it is asked for. @type {{paper: Paper, restored: boolean} | null} */
let awaited = null;

/** Whether the add screen shows a paper on its way. */
function addWatches() {
  return awaited !== null && dialog('add').open;
}

/** Open the add screen, as a step of its own in the browser's history, so that going back closes it. */
function openAdd() {
  if (!home || dialog('add').open) return;
  awaited = null;
  adding = new Adding(!home.sources.github);
  field('add-find').value = field('add-typed').value = '';
  box('add-trouble').textContent = '';
  dialog('add').showModal();
  dialog('add').scrollTop = 0;
  window.history.pushState({ limnAdd: true }, '');
  drawAdd();
  if (home.sources.github || home.sources.folders) {
    if (matchMedia('(pointer: fine)').matches) field('add-find').focus();
    else box('add-title').focus();
    void readPlaces(adding);
  } else button('add-back').focus();
}
/** Close it by a button. */
function leaveAdd() {
  dialog('add').close();
}
dialog('add').addEventListener('close', () => {
  adding = awaited = null;
  if (window.history.state?.limnAdd) window.history.back();
  const opener = button('add-open').hidden ? box('home-title') : button('add-open');
  if (!document.activeElement || document.activeElement === document.body) opener.focus();
});
window.addEventListener('popstate', () => {
  if (dialog('add').open && !window.history.state?.limnAdd) dialog('add').close();
});

/** Read what can be added: the folders, or the repositories, which the server first looks up anew. @param {Adding} mine */
async function readPlaces(mine) {
  mine.placesTrouble = '';
  const outcome = await (mine.fromFolder ? readFolders(mine) : readRepositories(mine));
  if (mine !== adding || outcome === null) return;
  mine.placesTrouble = failure(outcome);
  drawAdd();
}
/** @param {Adding} mine @returns {Promise<Refused | Lost | null>} why it did not work */
async function readFolders(mine) {
  const outcome = await ask('/api/sources/folders');
  if (!(outcome instanceof Answer)) return outcome;
  try {
    /** @type {Map<string, Manuscript[]>} */
    const found = new Map();
    for (const entry of asList(outcome.body.folders, (one) => one)) {
      const folder = asText(entry.folder);
      found.set(folder, [...(found.get(folder) ?? []), new Manuscript(entry)]);
    }
    mine.inFolders = found;
    mine.places = [...found].map(
      ([folder, all]) => new Place(folder, folder, all.every((one) => one.added) ? say('추가됨') : ''),
    );
  } catch {
    return new Lost();
  }
  if (mine === adding) drawAdd();
  return null;
}
/** @param {Adding} mine @returns {Promise<Refused | Lost | null>} */
async function readRepositories(mine) {
  let looked = false;
  for (let tries = 0; mine === adding && !awaited; tries++) {
    const outcome = await ask('/api/sources/github');
    if (!(outcome instanceof Answer)) return outcome;
    let busy = false,
      checked = '';
    try {
      busy = asFlag(outcome.body.busy);
      checked = asKnownText(outcome.body.checked);
      mine.problems = asList(outcome.body.problems, (entry) => Trouble.read(entry));
      const found = asList(outcome.body.repositories, (entry) => {
        const notes = [
          entry.private === true ? say('비공개') : '',
          asCount(entry.added) ? say('추가됨') : ago(asKnownText(entry.pushed)),
        ];
        return new Place(String(asCount(entry.id)), asText(entry.name), notes.filter(Boolean).join(' · '));
      });
      mine.places = checked || found.length ? found : null;
    } catch {
      return new Lost();
    }
    if (mine !== adding) return null;
    drawAdd();
    if (looked && !busy && (checked || tries > 10)) {
      mine.places ??= [];
      drawAdd();
      return null;
    }
    if (!looked && !busy) {
      const asked = await ask('/api/sources/refresh', {});
      if (!(asked instanceof Answer)) return asked;
    }
    looked = true;
    await pause(1000);
  }
  return null;
}

/** Choose a repository or a folder and find its manuscripts. @param {string} key */
function choosePlace(key) {
  if (!adding) return;
  adding.chosen = key;
  adding.main = '';
  adding.mayType = false;
  adding.mainsTrouble = '';
  adding.manuscripts = adding.fromFolder ? (adding.inFolders.get(key) ?? []) : null;
  box('add-trouble').textContent = '';
  field('add-typed').value = '';
  if (adding.manuscripts) preferFirst(adding);
  drawAdd();
  box('add-main').scrollIntoView({ block: 'nearest' });
  if (!adding.fromFolder) void readManuscripts(adding, key);
}
/** Start with the first manuscript that is not on the list yet. @param {Adding} mine */
function preferFirst(mine) {
  mine.main = mine.manuscripts?.find((one) => !one.added)?.main ?? '';
}
/** Have the server look through a repository and show what it finds. @param {Adding} mine @param {string} key */
async function readManuscripts(mine, key) {
  const current = () => mine === adding && mine.chosen === key;
  const gaveUp = (/** @type {string} */ text) => {
    if (!current()) return;
    mine.manuscripts = [];
    mine.mainsTrouble = text;
    drawAdd();
  };
  const asked = await ask('/api/sources/refresh', { repository: Number(key) });
  if (!(asked instanceof Answer)) return gaveUp(failure(asked));
  for (let tries = 0; current(); tries++) {
    const outcome = await ask('/api/sources/github/manuscripts?repository=' + encodeURIComponent(key));
    if (!(outcome instanceof Answer)) return gaveUp(failure(outcome));
    if (!current()) return;
    try {
      if (!asFlag(outcome.body.busy) && (asKnownText(outcome.body.checked) || outcome.body.error || tries > 10)) {
        mine.manuscripts = asList(outcome.body.manuscripts, (entry) => new Manuscript(entry));
        mine.mayType = asFlag(outcome.body.truncated) || !mine.manuscripts.length;
        if (outcome.body.error)
          mine.mainsTrouble = Trouble.read(outcome.body).sentence(say('이 저장소를 살펴보지 못했습니다.'));
        preferFirst(mine);
        drawAdd();
        return;
      }
    } catch {
      return gaveUp(failure(new Lost()));
    }
    await pause(1000);
  }
}

/**
 * What to look for among the names: a pasted GitHub address is its owner/name.
 * @param {string} typed
 */
function wantedName(typed) {
  const text = typed.normalize('NFC').trim().toLowerCase();
  const address =
    /^(?:https?:\/\/)?(?:www\.)?github\.com\/([^/\s]+\/[^/\s?#]+)|^git@github\.com:([^/\s]+\/[^/\s]+)/.exec(text);
  return (address?.[1] ?? address?.[2] ?? text).replace(/\.git$/, '');
}

/** One choice of a list: a radio button with its words. @param {string} group @param {string} value @param {string} name @param {string} small @param {string} note @param {boolean} on @param {boolean} off @param {() => void} choose */
function option(group, value, name, small, note, on, off, choose) {
  const input = make('input', {
    type: 'radio',
    name: group,
    value,
    disabled: off,
    'data-key': group + '/' + value,
    change: choose,
  });
  input.checked = on;
  return make(
    'label',
    { class: 'opt' },
    input,
    make('span', { translate: 'no' }, name, small ? make('small', {}, small) : null),
    note ? make('em', {}, note) : null,
  );
}

/** The path the person means: the chosen manuscript's, or the typed one when there is one. @param {Adding} mine */
function wantedMain(mine) {
  const typed = mine.mayType ? field('add-typed').value.trim() : '';
  return typed || mine.main;
}
/** Whether a path can name a manuscript inside the place. @param {string} path */
const plausible = (path) =>
  /\.(tex|typ)$/i.test(path) &&
  !/^[/\\~]|\\/.test(path) &&
  !path.split('/').some((name) => name === '..' || name === '');

/** Draw the add screen's form. */
function drawAdd() {
  const mine = adding;
  if (!mine || !home) return;
  const { github, folders } = home.sources;
  box('add-form').hidden = awaited !== null;
  box('add-progress').hidden = awaited === null;
  if (awaited) return drawProgress();
  box('add-choices').hidden = !github && !folders;
  box('add-none').replaceChildren(
    ...(github || folders
      ? []
      : [
          make(
            'p',
            {},
            say(
              '아직 고를 수 있는 저장소나 폴더가 없습니다. 서버 관리자가 아래 명령 가운데 하나를 먼저 실행해야 합니다.',
            ),
          ),
          commandLine(say('GitHub 저장소를 읽을 토큰 넣기'), 'limn home github add <owner>'),
          commandLine(say('이 서버의 폴더 허용하기'), 'limn home roots add <folder>'),
        ]),
  );
  box('add-source').hidden = !github || !folders;
  for (const choice of box('add-source').querySelectorAll('button'))
    choice.setAttribute('aria-pressed', String((choice.dataset.source === 'folder') === mine.fromFolder));
  const find = field('add-find');
  find.placeholder = mine.fromFolder ? say('폴더 이름이나 경로') : say('저장소 이름이나 주소');
  find.setAttribute('aria-label', mine.fromFolder ? say('폴더 찾기') : say('저장소 찾기'));
  box('add-problems').replaceChildren(
    ...mine.problems.map((trouble) => warning(trouble.sentence(say('GitHub의 일부 저장소를 읽지 못했습니다.')))),
  );
  keepFocus(() => {
    drawPlaces(mine);
    drawMains(mine);
  }, box('add-title'));
  button('add-go').disabled = mine.sending || !mine.chosen || !plausible(wantedMain(mine));
}
/** A command an administrator types, under what it is for. @param {string} purpose @param {string} command */
const commandLine = (purpose, command) =>
  make(
    'div',
    {},
    make('p', { class: 'hint' }, purpose),
    make('div', { class: 'code' }, make('code', { translate: 'no' }, command)),
  );

/** The repositories or folders that the search leaves. @param {Adding} mine */
function drawPlaces(mine) {
  const places = box('add-places'),
    wanted = wantedName(field('add-find').value);
  places.setAttribute('aria-label', mine.fromFolder ? say('폴더') : say('저장소'));
  const found = (mine.places ?? []).filter(
    (place) => place.key === mine.chosen || place.name.normalize('NFC').toLowerCase().includes(wanted),
  );
  if (found.length) {
    places.replaceChildren(
      ...found.map((place) =>
        option('place', place.key, place.name, '', place.note, place.key === mine.chosen, false, () =>
          choosePlace(place.key),
        ),
      ),
    );
    return;
  }
  const text = mine.placesTrouble
    ? mine.placesTrouble
    : mine.places === null
      ? say('불러오고 있습니다.')
      : mine.fromFolder
        ? mine.places.length
          ? say('이 서버에 그런 폴더가 없습니다.')
          : say('허용된 폴더에서 원고를 찾지 못했습니다.')
        : mine.places.length
          ? say('이 서버가 볼 수 있는 저장소 중에는 없습니다.')
          : say('이 서버가 볼 수 있는 저장소가 없습니다.');
  places.replaceChildren(
    make(
      'div',
      { class: 'blank' },
      make('p', {}, text),
      mine.placesTrouble
        ? make(
            'button',
            { class: 'strong', 'data-key': 'places/again', click: () => void readPlaces(mine) },
            say('다시 시도'),
          )
        : null,
    ),
  );
}

/** The chosen place's manuscripts and what adding one means. @param {Adding} mine */
function drawMains(mine) {
  box('add-main').hidden = !mine.chosen;
  if (!mine.chosen) return;
  const list = mine.manuscripts;
  box('add-path').hidden = !mine.mayType;
  if (list === null) box('add-mains').replaceChildren(make('p', { class: 'hint' }, say('원고를 찾고 있습니다.')));
  else {
    const shown = make('div', { class: 'box', role: 'radiogroup', 'aria-labelledby': 'add-main-title' });
    for (const one of list)
      shown.append(
        option(
          'main',
          one.main,
          one.title || one.main,
          one.title ? one.main : '',
          one.added ? say('추가됨') : '',
          one.main === mine.main,
          one.added,
          () => {
            mine.main = one.main;
            field('add-typed').value = '';
            drawAdd();
          },
        ),
      );
    const scrolled = box('add-mains').querySelector('.box')?.scrollTop ?? 0;
    box('add-mains').replaceChildren(
      ...(mine.mainsTrouble
        ? [
            warning(mine.mainsTrouble),
            make(
              'button',
              { class: 'strong', 'data-key': 'mains/again', click: () => choosePlace(mine.chosen) },
              say('다시 시도'),
            ),
          ]
        : list.length
          ? []
          : [make('p', { class: 'hint' }, say('원고를 찾지 못했습니다. 경로를 알면 직접 적으세요.'))]),
      ...(list.length ? [shown] : []),
      ...(list.length && mine.mayType
        ? [make('p', { class: 'hint' }, say('파일이 많아 일부만 살펴봤습니다. 여기에 없으면 경로를 직접 적으세요.'))]
        : []),
    );
    shown.scrollTop = scrolled;
  }
  const chosen = list?.find((one) => one.main === wantedMain(mine));
  box('add-says').replaceChildren(
    ...(chosen?.former
      ? [make('p', {}, say('전에 연결했다가 뺀 원고입니다. 추가하면 그때의 핀이 함께 돌아옵니다.'))]
      : []),
    make(
      'p',
      { class: 'hint' },
      mine.fromFolder
        ? say(
            '연결하면 이 서버에 들어오는 모두가 이 폴더의 파일을 볼 수 있습니다. 파일을 저장하면 PDF를 다시 만듭니다.',
          )
        : say(
            '연결하면 이 서버에 들어오는 모두가 이 저장소의 파일을 볼 수 있습니다. 기본 브랜치에 새 커밋이 올라오면 PDF를 다시 만듭니다.',
          ),
    ),
  );
}

/** Ask for the paper and show it on its way. */
async function sendAdd() {
  const mine = adding;
  if (!mine || mine.sending || !mine.chosen) return;
  const main = wantedMain(mine);
  if (!plausible(main)) return;
  mine.sending = true;
  box('add-trouble').textContent = '';
  drawAdd();
  const outcome = await ask(
    '/api/papers/add',
    mine.fromFolder
      ? { source: 'folder', folder: mine.chosen, main }
      : { source: 'github', repository: Number(mine.chosen), main },
  );
  mine.sending = false;
  void refresh();
  if (mine !== adding) {
    if (!(outcome instanceof Answer)) toast(failure(outcome)); // the screen was closed meanwhile
    return;
  }
  if (outcome instanceof Answer) {
    try {
      awaited = { paper: new Paper(asRecord(outcome.body.paper)), restored: outcome.body.restored === true };
      drawAdd();
      box('add-progress-title').focus();
      dialog('add').scrollTop = 0;
    } catch {
      leaveAdd(); // it was taken: the list shows it
    }
    return;
  }
  box('add-trouble').textContent = failure(outcome);
  drawAdd();
  box('add-trouble').scrollIntoView({ block: 'nearest' });
}

let progressDrawnFrom = '';
/** The paper on its way; once it can be read it opens. */
function drawProgress() {
  if (!awaited || !addWatches()) {
    progressDrawnFrom = '';
    return;
  }
  const { restored } = awaited,
    paper = papers?.find((one) => one.id === awaited?.paper.id) ?? awaited.paper,
    condition = paper.condition;
  if (condition instanceof Ready && condition.answering) {
    awaited = null;
    window.location.replace(paper.address); // in the place of the add screen's own step, so that back is the list
    return;
  }
  const from = JSON.stringify([paper, condition.constructor.name, [...asking]]);
  if (from === progressDrawnFrom) return;
  progressDrawnFrom = from;
  const place = box('add-progress'),
    trouble =
      condition instanceof Failed ? condition.trouble : condition instanceof Stopped ? condition.stoppedBy : null,
    step = condition instanceof Connecting ? condition.step : 2;
  place.classList.toggle('runs', !trouble);
  keepFocus(
    () =>
      place.replaceChildren(
        drawnCover(),
        make(
          'h2',
          { id: 'add-progress-title', tabindex: '-1', 'data-key': 'progress/title', translate: 'no' },
          paper.title,
        ),
        ...(trouble
          ? [make('p', { class: 'trouble' }, trouble.sentence(say('논문을 연결하지 못했습니다.')))]
          : [
              stepsOf(paper, step),
              ...(restored ? [make('p', { class: 'hint' }, say('전에 남긴 핀도 함께 돌아옵니다.'))] : []),
              make('p', { class: 'hint' }, say('이 화면을 닫아도 계속됩니다. 진행은 논문 목록에서 볼 수 있습니다.')),
            ]),
        make(
          'div',
          { class: 'act' },
          make('button', { 'data-key': 'progress/list', click: leaveAdd }, say('목록으로')),
          folderButton(paper),
          trouble && paper.may.retry ? actionButton(paper, 'retry', say('다시 시도'), true) : null,
        ),
      ),
    dialog('add'),
  );
  box('add-state').textContent = trouble
    ? trouble.sentence(say('논문을 연결하지 못했습니다.'))
    : say('{n}단계: {step}', { n: step + 1, step: place.querySelector('.now')?.textContent ?? '' });
}

// ---------------------------------------------------------------- connecting an agent

/** A one-time code inside the command that uses it. */
class Code {
  /** @param {Record<string, unknown>} body */
  constructor(body) {
    this.command = asText(body.command);
    this.until = Date.now() + asCount(body.expires_in) * 1000;
    this.used = false;
  }
  /** Whole seconds it can still be used for; 0 once it is used or old. */
  left() {
    return this.used ? 0 : Math.max(0, Math.ceil((this.until - Date.now()) / 1000));
  }
}
/** An agent that holds a token of this server. */
class Agent {
  /** @param {Record<string, unknown>} entry */
  constructor(entry) {
    this.id = asText(entry.id);
    this.device = asText(entry.device);
    this.owner = asKnownText(entry.owner_name) || asKnownText(entry.owner);
    this.created = asKnownText(entry.created);
    this.mine = asFlag(entry.mine);
  }
}
/** @type {Code | null} */
let code = null;
let codeAsked = false;
let asMcp = false;
/** @type {Agent[] | null} */
let agents = null;
/** @type {ReturnType<typeof setInterval> | undefined} */
let connectTimer;

/** Open the connect dialog with a code that works. */
function openConnect() {
  if (dialog('connect').open) return;
  dialog('connect').showModal();
  box('connect-title').focus();
  box('connect-trouble').textContent = box('connect-state').textContent = '';
  drawAgents();
  drawCode();
  if (!code?.left()) void newCode();
  void readAgents();
  let ticks = 0;
  connectTimer = setInterval(() => {
    drawCode();
    if (++ticks % 5 === 0 && !document.hidden) void readAgents();
  }, 1000);
}
dialog('connect').addEventListener('close', () => clearInterval(connectTimer));

/** Ask for a new code. */
async function newCode() {
  if (codeAsked) return;
  codeAsked = true;
  box('connect-trouble').textContent = '';
  drawCode();
  const outcome = await ask('/api/agents/code', {});
  codeAsked = false;
  try {
    if (outcome instanceof Answer) code = new Code(outcome.body);
    else box('connect-trouble').textContent = failure(outcome);
  } catch {
    box('connect-trouble').textContent = failure(new Lost());
  }
  drawCode();
}

/** The command as the chosen way needs it. @param {Code} given */
const commandOf = (given) => given.command + (asMcp ? ' --mcp' : '');

/** Show the command and how long its code lasts. */
function drawCode() {
  const left = code?.left() ?? 0,
    over = code !== null && !left,
    command = code ? commandOf(code) : '';
  for (const choice of box('connect-how').querySelectorAll('button'))
    choice.setAttribute('aria-pressed', String((choice.dataset.how === 'mcp') === asMcp));
  if (box('connect-command').textContent !== command) box('connect-command').textContent = command;
  box('connect-command').parentElement?.classList.toggle('over', over);
  button('connect-copy').disabled = !left;
  button('connect-new').disabled = codeAsked;
  const minutes = Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0');
  const text = code?.used
    ? say('이 코드는 이미 썼습니다.')
    : over
      ? say('코드의 시간이 지났습니다. 새 코드를 받으세요.')
      : code
        ? say('한 번만 쓸 수 있습니다. 남은 시간 {time}', { time: minutes })
        : codeAsked
          ? say('명령을 만들고 있습니다.')
          : '';
  box('connect-left').textContent = text;
  if (over && box('connect-state').textContent !== text) box('connect-state').textContent = text;
  if (!over && box('connect-state').textContent) box('connect-state').textContent = '';
}

/** Read the agents; one of mine that was not there before has used the code on the screen. */
async function readAgents() {
  const outcome = await ask('/api/agents');
  if (!(outcome instanceof Answer)) return;
  try {
    const before = agents;
    agents = asList(outcome.body.agents, (entry) => new Agent(entry));
    const come = before && agents.find((one) => one.mine && !before.some((old) => old.id === one.id));
    if (come && code && !code.used) {
      code.used = true;
      drawCode();
      toast(say('{device}의 에이전트를 연결했습니다.', { device: come.device }));
    }
  } catch {
    return;
  }
  drawAgents();
}

/** The lists of agents: the person's own, and for an owner everyone else's. */
function drawAgents() {
  /** @param {Agent[]} some */
  const rows = (some) =>
    some.map((one) =>
      make(
        'div',
        { class: 'agent-row' },
        make('span', { class: 'face agent', 'aria-hidden': 'true' }, icon('bot')),
        make(
          'div',
          { translate: 'no' },
          one.device,
          make(
            'small',
            {},
            [one.mine ? '' : one.owner, say('{when} 연결', { when: ago(one.created) })].filter(Boolean).join(' · '),
          ),
        ),
        make(
          'button',
          {
            'data-key': 'agent/' + one.id,
            'aria-label': say('{device} 연결 끊기', { device: one.device }),
            click: () => void revoke(one),
          },
          say('연결 끊기'),
        ),
      ),
    );
  if (!agents) return;
  const own = agents.filter((one) => one.mine),
    others = agents.filter((one) => !one.mine);
  keepFocus(
    () =>
      box('connect-agents').replaceChildren(
        make('h3', {}, say('내 에이전트')),
        ...(own.length ? rows(own) : [make('p', { class: 'hint' }, say('연결된 에이전트가 없습니다.'))]),
        ...(others.length ? [make('h3', {}, say('다른 사람의 에이전트')), ...rows(others)] : []),
      ),
    box('connect-title'),
  );
}

/** Take an agent's token away, once the person has said so. @param {Agent} agent */
async function revoke(agent) {
  const yes = await confirmed(
    say('이 에이전트의 연결을 끊을까요?'),
    say('{device}의 에이전트는 이 서버의 핀을 더 읽거나 고칠 수 없습니다. 다시 쓰려면 새로 연결해야 합니다.', {
      device: agent.device,
    }),
    say('연결 끊기'),
  );
  if (!yes) return;
  const outcome = await ask(`/api/agents/${encodeURIComponent(agent.id)}/revoke`, {});
  toast(outcome instanceof Answer ? say('연결을 끊었습니다.') : failure(outcome));
  await readAgents();
}

/** Copy the command; without the clipboard it is selected for the person to copy. */
async function copyCommand() {
  if (!code?.left()) return;
  try {
    await navigator.clipboard.writeText(commandOf(code));
    toast(say('복사했습니다.'));
  } catch {
    window.getSelection()?.selectAllChildren(box('connect-command'));
    toast(say('복사하지 못했습니다. 선택된 명령을 직접 복사하세요.'));
  }
}

// ---------------------------------------------------------------- start

const MENU_AGAIN = 'limnHomeAccount';
/** Load the page in another language, with the account panel open where it was. @param {string} language */
function chooseLanguage(language) {
  const address = new URL(window.location.href);
  address.hash = '';
  address.searchParams.delete('lang');
  try {
    localStorage.setItem('limnLang', language);
    sessionStorage.setItem(MENU_AGAIN, '1');
  } catch {
    address.searchParams.set('lang', language); // without storage the address carries the choice
  }
  if (address.href === window.location.href) window.location.reload();
  else window.location.replace(address);
}
/** Open the account panel again after chooseLanguage. */
function openAccountAgain() {
  try {
    if (!sessionStorage.getItem(MENU_AGAIN)) return;
    sessionStorage.removeItem(MENU_AGAIN);
  } catch {
    return;
  }
  togglePanel(button('account-open'), box('account'));
  const chosen = box('lang').querySelector('[aria-pressed=true]');
  if (chosen instanceof HTMLElement) chosen.focus();
}

/** Connect the page's own controls. */
function listen() {
  field('find').addEventListener('input', drawList);
  box('filter').addEventListener('click', (event) => {
    const chosen = event.target instanceof Element ? event.target.closest('button') : null;
    if (!chosen) return;
    onlyReview = chosen.dataset.filter === 'review';
    drawList();
  });
  button('account-open').addEventListener('click', () => togglePanel(button('account-open'), box('account')));
  for (const choice of box('lang').querySelectorAll('button')) {
    choice.setAttribute('aria-pressed', String(choice.dataset.lang === document.documentElement.lang));
    choice.addEventListener('click', () => chooseLanguage(choice.dataset.lang ?? ''));
  }
  button('add-open').addEventListener('click', openAdd);
  button('add-back').addEventListener('click', leaveAdd);
  button('add-cancel').addEventListener('click', leaveAdd);
  button('add-go').addEventListener('click', () => void sendAdd());
  field('add-find').addEventListener('input', drawAdd);
  field('add-typed').addEventListener('input', drawAdd);
  field('add-typed').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) void sendAdd();
  });
  box('add-source').addEventListener('click', (event) => {
    const chosen = event.target instanceof Element ? event.target.closest('button') : null;
    const fromFolder = chosen?.dataset.source === 'folder';
    if (!chosen || adding?.fromFolder === fromFolder || adding?.sending) return;
    adding = new Adding(fromFolder);
    field('add-find').value = box('add-trouble').textContent = '';
    drawAdd();
    void readPlaces(adding);
  });
  button('connect-open').addEventListener('click', openConnect);
  button('connect-close').addEventListener('click', () => dialog('connect').close());
  button('connect-new').addEventListener('click', () => void newCode());
  button('connect-copy').addEventListener('click', () => void copyCommand());
  box('connect-how').addEventListener('click', (event) => {
    const chosen = event.target instanceof Element ? event.target.closest('button') : null;
    if (!chosen) return;
    asMcp = chosen.dataset.how === 'mcp';
    drawCode();
  });
  for (const id of ['connect', 'ask'])
    dialog(id).addEventListener('click', (event) => {
      if (event.target !== dialog(id)) return;
      const edge = dialog(id).getBoundingClientRect();
      const inside =
        event.clientX >= edge.left &&
        event.clientX <= edge.right &&
        event.clientY >= edge.top &&
        event.clientY <= edge.bottom;
      if (!inside) dialog(id).close();
    });
  button('ask-no').addEventListener('click', () => dialog('ask').close());
  button('ask-yes').addEventListener('click', () => dialog('ask').close('yes'));
  button('refused-again').addEventListener('click', () => void refresh());
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) clearTimeout(refreshTimer);
    else void refresh();
  });
  window.addEventListener('online', () => void refresh());
}

await readWords();
if (ENGLISH) translatePage();
document.documentElement.removeAttribute('data-words');
listen();
drawList();
await refresh();
openAccountAgain();
