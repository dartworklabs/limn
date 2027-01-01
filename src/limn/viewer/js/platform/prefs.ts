// ------------------------------------------- Preferences (merged save): per-device pinPrefs, list-section state, theme
import { BASE, own } from './base.ts';
import { translateTemplate, translate } from './i18n.ts';
import { LIST_ORDER, isRecord } from './tables.ts';
import { $, findAll } from './dom.ts';
import { roveSegment } from './segments.ts';
const LIGHT_SCHEME_QUERY = matchMedia('(prefers-color-scheme: light)');

// This device's preferences (localStorage pinPrefs) by key, each as stored: every reader checks its own key's type and
// takes its default for any other value. Not an object (nothing stored, or unreadable): none. They are the reader's
// taste, so every paper of one origin shares them - but for the keys that name a document (PAPER_PREFERENCES), which
// one of several papers keeps in a record of its own (ownPrefs).
function prefs(): Record<string, unknown> {
  return BASE ? { ...sharedPrefs(), ...ownPrefs() } : sharedPrefs();
}
// The preference keys whose value is a document of this paper: the one on screen last, and the side pane's.
const PAPER_PREFERENCES = ['lastDoc', 'splitDoc'];
function sharedPrefs(): Record<string, unknown> {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem('pinPrefs') || '{}');
    return isRecord(stored) ? stored : {};
  } catch (error) {
    return {};
  }
}
// This paper's own record, of one among several: each of PAPER_PREFERENCES, undefined where nothing is stored, so what
// the shared record may hold under that key is never read as this paper's.
function ownPrefs(): Record<string, unknown> {
  let stored: unknown = null;
  try {
    stored = JSON.parse(localStorage.getItem(own('pinPrefs')) || '{}');
  } catch (error) {}
  const record = isRecord(stored) ? stored : {};
  return Object.fromEntries(PAPER_PREFERENCES.map((key) => [key, record[key]]));
}
function savePrefs(patch: Record<string, unknown>) {
  const isOwn = ([key]: [string, unknown]) => !!BASE && PAPER_PREFERENCES.includes(key),
    entries = Object.entries(patch),
    mine = entries.filter(isOwn),
    shared = entries.filter((entry) => !isOwn(entry));
  try {
    if (mine.length)
      localStorage.setItem(own('pinPrefs'), JSON.stringify({ ...ownPrefs(), ...Object.fromEntries(mine) }));
    if (shared.length || !mine.length)
      localStorage.setItem('pinPrefs', JSON.stringify(Object.assign(sharedPrefs(), Object.fromEntries(shared))));
  } catch (error) {}
}
// Applies the saved panel width, and drops the keys of the [줄바꿈] toggles (wrap, diffWrap) a stored pinPrefs may
// still carry: the source and the diff always wrap. The saved page scale is read per document when its pages are built
// (savedScale).
(function () {
  const stored = sharedPrefs();
  if (stored.side) $('#right').style.width = String(stored.side) + 'px';
  if ('wrap' in stored || 'diffWrap' in stored) {
    delete stored.wrap;
    delete stored.diffWrap;
    try {
      localStorage.setItem('pinPrefs', JSON.stringify(stored));
    } catch (error) {}
  }
})();
// Read legacy panel preferences without writing them back. SECTION_SEEN holds, per section, the ids known at
// the first load plus everything the section held while expanded - while collapsed, a listed id not in it is counted as
// 'new N' on the header.
const SECTION_OPEN_DEFAULT = { open: true, review: true, done: false };
function readSectionsExpanded(saved?: unknown) {
  const expanded: Record<string, boolean> = Object.assign({}, SECTION_OPEN_DEFAULT);
  if (isRecord(saved))
    for (const section in SECTION_OPEN_DEFAULT)
      if (typeof saved[section] === 'boolean') expanded[section] = saved[section];
  return expanded;
}
function countNewInSection(seen: Set<number> | null, ids: number[]) {
  if (!seen) return 0;
  return ids.filter((id: number) => !seen.has(id)).length;
}
// Interpret an old single expanded section as the initial tab. Ambiguous
// accordion preferences start at open pins. Tab changes stay local to this visit.
const SECTION_OPEN = readSectionsExpanded(prefs().sec);
selectSection(!SECTION_OPEN.open && SECTION_OPEN.review ? 'review' : 'open');
interface SectionSeenState {
  open: Set<number> | null;
  review: Set<number> | null;
  done: Set<number> | null;
}
const SECTION_SEEN: SectionSeenState = {
  open: null,
  review: null,
  done: null,
};
// The pin list's order (docs/handbook/viewer.md §목록 순서): one choice for this browser across documents, remembered
// in pinPrefs.order. Returns the saved value when it names an order, else the default: newest first.
function listOrderOf(saved: unknown): string {
  return Object.values(LIST_ORDER).find((order) => order === saved) || LIST_ORDER.NEW;
}
let ORDER = listOrderOf(prefs().order);

const THEMES = ['system', 'light', 'dark'],
  THEME_NAME = { system: '시스템', light: '밝게', dark: '어둡게' };
// Applies the saved theme (system, light or dark; light by default): the page's data-theme and [더보기]'s theme
// segments - the saved one checked, and under 시스템 what the system gives now ('지금 밝게'). The segments are the one
// theme control on every layout.
function applyTheme() {
  const saved = prefs().theme,
    theme = typeof saved === 'string' && THEMES.includes(saved) ? saved : 'light';
  const shownTheme =
    theme === 'system' ? (LIGHT_SCHEME_QUERY.matches ? 'light' : 'dark') : theme === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', shownTheme);
  for (const radio of findAll(document, '#m-theme [role=radio]', HTMLElement)) {
    const on = radio.dataset.theme === theme;
    radio.setAttribute('aria-checked', String(on));
    radio.classList.toggle('on', on);
  }
  roveSegment($('#m-theme')); // the group's one Tab stop is the word now chosen (platform/segments.ts)
  const now = $('#m-theme-now');
  if (now) {
    now.hidden = theme !== 'system';
    now.textContent = translateTemplate('지금 {name}', { name: translate(THEME_NAME[shownTheme]) });
  }
}
LIGHT_SCHEME_QUERY.addEventListener('change', applyTheme);
// [더보기]'s theme segment: saves `theme` (one of THEMES) and applies it at once - the change is its own preview,
// another segment its undo.
function setTheme(theme: string | undefined) {
  if (theme === undefined || !THEMES.includes(theme)) return;
  savePrefs({ theme: theme });
  applyTheme();
}

function selectSection(section: keyof SectionSeenState) {
  for (const key in SECTION_OPEN) SECTION_OPEN[key] = key === section;
}
// Sets the ids list section `section` has seen, for another module that changes them (ADR-0042 D1).
function setSectionSeen(section: keyof SectionSeenState, ids: Set<number> | null) {
  SECTION_SEEN[section] = ids;
}
// Sets ORDER, which this module declares, for another module that changes it (ADR-0042 D1); answers the value.
function setOrder<Value extends typeof ORDER>(value: Value): Value {
  ORDER = value;
  return value;
}
export {
  ORDER,
  SECTION_OPEN,
  SECTION_SEEN,
  selectSection,
  setSectionSeen,
  applyTheme,
  listOrderOf,
  prefs,
  savePrefs,
  countNewInSection,
  setOrder,
  setTheme,
  LIGHT_SCHEME_QUERY,
};
