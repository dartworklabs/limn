// Shapes of the viewer's own screen state (docs/handbook/viewer.md §여러 문서 전환, 화면 상태의 소유자). Types only;
// none of this is stored or sent as it is.

// The open edit card (app/state.ts EDITOR.current): the pin it edits, its card element, the request's base revision, the
// range being edited with its ladder and snippet, the values it opened with (orig) to tell what changed.
/** An active card keeps original values and copied mention hints so later changes can be saved against its baseline. */
interface EditCard {
  id: number;
  el: HTMLElement;
  base_rev: number | undefined;
  file?: string;
  name: string;
  lo?: number;
  hi?: number;
  scope: string | null;
  kind?: string;
  env: string | null;
  levels: Rung[];
  n_lines: number | null;
  snippet: string;
  orig: { lo?: number; hi?: number; scope: string | null; note: string; mentions: readonly string[]; kind_req: string; assignee: string };
  assignee: string;
  doc: string;
  region: boolean;
  pinEl: PinElement | null;
  page: number;
  quote: string;
  kind_req: string;
  sg: SuggestDraft;
  theirs?: string | null; // the note a rival edit wrote meanwhile (a 409): the card's note is not saved over it unless overwrite
  overwrite?: boolean; // the person chose [내 메모로 덮어쓰기] after seeing theirs
  noteOnly?: boolean; // the pin was closed meanwhile (a 409 done): it takes no suggestion, so a save leaves the draft out
}

// A suggested edit being written (composer/flow-suggest.ts; the composer's SUGGEST_DRAFT, composer/state-suggest.ts; an edit card's sg): whether its editor is on, the text it
// holds, the text it was filled from (base, null before the first fill) and the lines that base is (file, lo, hi), the
// suggestion the pin had when its edit card opened (had), the current text a 409 answered with and the lines it is
// (current), the lines being read now ('file:lo-hi', and '@' the version they were counted in; reading) and the last
// read that failed: its lines, whether it was a fill and why (fail).
interface SuggestDraft {
  on: boolean;
  text: string;
  base: string | null;
  file: string | null;
  lo: number;
  hi: number;
  had: PinSuggest | null;
  current: { text: string; file: string | null; lo: number; hi: number } | null;
  reading: string;
  fail: { key: string; fill: boolean; why: string } | null;
}

// What the composer chooses on a selection (app/state.ts COMPOSE.current): the ladder rung (scope) and its
// environment, the element the range follows (elSel), and the overlap it reports (rel).
interface ComposerChoice {
  scope?: string | null;
  env?: string | null;
  elSel?: PinElement | null;
  rel?: PickOverlap[];
}

// A drag on the PDF: POST /api/pick's answer, or a drag whose pick could not be sent (offline/flow.ts offlinePick,
// offline: no lines, and its box in PDF points is kept so the same coordinates can be sent to pick once the
// connection is back).
interface PagePick extends PickAnswer, ComposerChoice {
  downhill?: boolean; // The diagonal used for this drag, kept in the tab draft only.
  offline?: boolean;
  rect?: { x0: number; y0: number; x1: number; y1: number } | null;
}

// Lines picked on a drawn Markdown or text document (markdown/flow-pick.ts pickLines): the lines and their ladder, with no
// page, box or build, no score and no warning. src_mtime is the version of the source the lines on screen were drawn
// from.
interface LinePick extends ComposerChoice {
  kind: 'lines';
  doc: string | null;
  file: string;
  name: string;
  lo: number;
  hi: number;
  raw_lo: number;
  raw_hi: number;
  score: null;
  warn: null;
  snippet: string;
  levels: Rung[];
  default_level: string;
  n_lines: number;
  quote: string;
  overlaps: PickOverlap[];
  src_mtime?: number;
  // what only a drag on the PDF has
  page?: undefined;
  frac?: undefined;
  pdf_build?: undefined;
  via?: undefined;
  fill?: undefined;
  rival?: undefined;
  el?: undefined;
  path_names?: undefined;
  view_only?: undefined;
  pdf?: undefined;
  n_chars?: undefined;
  offline?: undefined;
  rect?: undefined;
}

// The composer's selection: a drag on the PDF or lines of a drawn document. selection.page tells them apart.
type ComposerSelection = PagePick | LinePick;

// A pin's location being placed again (composer/flow-repick.ts REPICK): the pin, where it was, the drawn box, the new
// candidate, and the revision a confirm saves against when no edit card holds one (a badge drag's).
interface Repick {
  id: number;
  from: { lo?: number; hi?: number; page: number; region: boolean };
  box: HTMLElement | null;
  cand: ComposerSelection | null;
  base_rev: number;
  /** Its new place is being saved: the answer is not here yet. */
  saving?: boolean;
}

/** A closed nonblank reply keeps its text and the recipient logins selected for tags that remain in that text. */
interface ReplyDraft {
  readonly text: string;
  readonly mentions: readonly string[];
  readonly kept?: string;
}

// The open reply box (pins/flow-reply.ts REPLY): its pin, its element, and whether the outcome toggle is flipped and which way.
// kept, here and on a draft, names the stored copy of a reply that could not be sent (pins/state-unsent.ts).
interface ReplyBox {
  kept?: string;
  id: number;
  flip: boolean;
  toggle: string | null;
  el: HTMLElement;
}

// A message's one action (platform/notices.ts): its button's label (Korean, translated when drawn), its description and what it does;
// wait = it sends a request, and the message stays (busy) until that is answered (noticeAct).
interface NoticeAct {
  label: string;
  tip?: string;
  wait?: boolean;
  stay?: boolean; // the action runs and the message stays (the next changed place, documents/flow-updates.ts)
  fn: (run?: NoticeRun) => unknown;
}

// What noticeAct tells an action that waits while it runs: away() = its answer is late (NOTICE_ACT_WAIT) and the person has
// put the focus somewhere since the press - the action then takes no focus.
interface NoticeRun {
  away(): boolean;
}

// A message in context (platform/notices.ts, docs/handbook/viewer.md §알림 자리): what it says and how (a chip shows its short label),
// where it is drawn (place, and the banner host, the pin, list section and pin before it for an undo, and for a row the pin
// as its card was drawn, which orders the row among the cards (rec); away once a row's card has left), how long it lives, the chip it marks (dot), the hint topic, the duplicate keys of the status line, whether it is
// read out as an alert and comes first on the line (alert), whether its action's request is out (busy), the error source it
// stands for (one entry each), whether it offers an undo (never evicted), whether a mouse is on it (hover) and its window is
// held (held), and what runs when it leaves (gone). el is made once and moved.
interface Notice {
  anchor?: DOMRect; // On-document action whose mark can disappear during the undo window.
  n: number;
  quiet: boolean; // said when it came (a save chip's undo moved to the line): not read out again
  place: string;
  host: string;
  pin: number | null;
  kept: number | null; // the offline queue's record an undo takes back (offline/flow.ts), which has no pin number yet
  sec: string;
  prev: number | null;
  rec: Pin | null;
  kind: string;
  title: string;
  desc: string;
  label: string;
  away: boolean;
  act: NoticeAct | null;
  literal: boolean;
  keys: string[];
  rank: number;
  at: number;
  life: string;
  dot: string;
  topic: string;
  save: boolean;
  pending: boolean;
  alert: boolean;
  busy: boolean;
  source: string;
  undo: boolean;
  hover: boolean;
  held: boolean;
  timer: ReturnType<typeof setTimeout> | undefined;
  gone: (() => void) | null;
  el: HTMLElement | null;
  group: string; // the group it says (groupNote): later events of that group merge into it
  keep: boolean; // never pushed off the line by its cap (a document's update, a gathered message)
  back: boolean; // stands behind the line's other messages: news of another document (documents/flow-updates.ts)
  dots: string[]; // the chips a gathered message marks (digestNote); else its one dot
  onEnd: ((acted: boolean, seen: boolean) => void) | null; // runs once as it goes: by its action, or seen ([x])
  items?: GatheredNote[]; // a gathered message's messages, as lineNote's arguments (digestNote)
  digestTitle?: string; // a gathered message's title
  brief?: string; // what a gathered message calls it
  digest?: boolean; // false: never gathered
}

// A message held by a gathering or folded in a gathered line (platform/notices.ts digestHold, digestNote): lineNote's
// arguments - what it says, its kind, its action and its options.
type GatheredNote = [message: string, kind: string, act: NoticeAct | null | undefined, options: Partial<Notice>];

// A send held back behind its undo (platform/notices.ts deferred()): run sends it now, cancel takes it back unsent; note is its undo.
interface Deferred {
  note: Notice | null;
  run: (leaving?: boolean) => void;
  cancel: () => void;
}

// The pin the changes view was opened for (revisions/flow.ts REVISION_VIEW.target), and how the commit was chosen for it (via, and
// tokOf, the commit id its close reference names).
interface RevTarget {
  id: number;
  file: string;
  name: string;
  lo?: number;
  hi?: number;
  page: number;
  ref: string;
  region: boolean;
  past?: boolean;
  commit?: string;
  via?: string;
  hit?: boolean;
  near?: boolean;
  tokOf?: string;
  mdcMsg?: string;   // the rendered compare's line about the pin's blocks (revisions/view-rendered-compare.ts ringPinBlocks)
}

// The changes view's quick range (revisions/flow.ts REVISION_VIEW.range, issue #188): mode is a RANGE_MODE value, start and end the
// commits it spans (start the older; equal for one commit), endSet whether the end was chosen (pressed after the start, or
// named by an update message), base the earlier selected snapshot or the update message's last seen commit.
interface RevRange {
  mode: string;
  start: string;
  end: string;
  endSet: boolean;
  base?: string;
}

// The last-seen commit of a document in this browser (localStorage limnRevSeen): its id and when, as MM-DD HH:MM.
interface RevSeen {
  id: string;
  at: string;
}

// The target a verdict pin is about (verdict/view-pins.ts verdictTargetOf): a key pins about one thing share, whether it is a page's
// whole target and its page, and for exact lines whether the pin is open (its lines matched to the text now) and its anchor.
interface VerdictTarget {
  key: string;
  whole: boolean;
  page: number;
  lines: { open: boolean; anchor: string | null } | null;
}

// A document's verdict order (verdict/view-pins.ts verdictOrder): its resolved targets' pins, newest first, and every resolved pin's
// current verdict by pin id.
interface VerdictOrder {
  groups: Map<string, { whole: boolean; page: number; pins: Pin[] }>;
  cur: Map<number, Pin>;
}
