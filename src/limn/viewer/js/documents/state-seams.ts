// ------------------------------------------------ What documents asks the features above it
// documents decides which document is open and when it is drawn, saved, left and refreshed; drawing it, its outline
// and page list, its search, its Markdown lines and the changes view, the drafts and edits on it, its pins and the
// browser notifications, the verdict's reading line, the queued pins and the pair place on the pages are the features
// above (pdf, markdown, revisions, composer, pins, verdict, offline). documents may not import them
// (docs/handbook/viewer.md §모듈 경계), so each need is a seam here: an interface for what documents asks, a
// registration function and an accessor. js/main.ts registers every seam once, at its top level before boot() runs (no
// code that runs while the script loads reaches one), and documents calls the registered function at the point, with
// the arguments and in the order it called the feature function directly. An accessor called before its registration
// throws, naming the seam.

// The pages of a PDF document (pdf/view-pages.ts, pdf/flow-open.ts, pdf/view-draw.ts): drawing them, their scale and
// the PDF.js document behind them.
interface PageSurface {
  /** Draws the open document's page elements (or hands a drawn document to its surface). */
  build(): void;
  /** Fits the page width to the room, once the pages are drawn. */
  fitWidth(): void;
  /** The widest page's width in points. */
  widestPoints(): number;
  /** The scale a document opens at without a kept view. */
  startScale(): number;
  /** Sizes the drawn pages again at the current scale. */
  reapplyScale(): void;
  /** Gives a page's box its picture in the build now on screen. */
  showPicture(pageBox: HTMLElement, page: PageImage): void;
  /** Opens the current build's PDF.js document. */
  openVector(): void;
  /** Lets go of every page drawn from the PDF.js document. */
  releaseVector(): void;
}
let PAGE_SURFACE: PageSurface | null = null;
// Registers the pages of a PDF document; js/main.ts calls it once.
function setPageSurface(surface: PageSurface) {
  PAGE_SURFACE = surface;
}
// The registered pages; throws before setPageSurface() has run.
function pageSurface(): PageSurface {
  if (!PAGE_SURFACE) throw new Error('setPageSurface() has not run: documents has no pages to draw');
  return PAGE_SURFACE;
}

// The ways around a PDF document (pdf/view-outline.ts, pdf/view-page-list.ts, pdf/flow.ts): its outline, its page
// list and its search, which the navigation sheet, the document menu and a switch use.
interface PageNavigation {
  /** Ends the search of the document being left. */
  leaveSearch(): void;
  /** Fits the search field to the nav bar's room. */
  fitSearch(): void;
  /** Closes the page list's popover; back gives the focus back to its button. */
  closePageList(back: boolean): void;
  /** The page of the outline's current section, 0 before one is known. */
  outlinePage(): number;
  /** Marks the outline's current section. */
  markOutline(): void;
  /** Draws the navigation sheet's page rows. */
  drawSheetPages(): void;
  /** Scrolls a page list (an element) to its current page's row. */
  revealPageRow(list: unknown): void;
  /** Gives a page list's (an element's) cut titles their whole text as a tip. */
  tipCutTitles(list: unknown): void;
}
let PAGE_NAVIGATION: PageNavigation | null = null;
// Registers the outline, the page list and the search; js/main.ts calls it once.
function setPageNavigation(navigation: PageNavigation) {
  PAGE_NAVIGATION = navigation;
}
// The registered outline, page list and search; throws before setPageNavigation() has run.
function pageNavigation(): PageNavigation {
  if (!PAGE_NAVIGATION) throw new Error('setPageNavigation() has not run: documents has no outline or page list');
  return PAGE_NAVIGATION;
}

// A place in a drawn document: the source line at the document area's top, the px of its element above that top, the
// kind of element it was read on (markdown/view-reading.ts lineKey), and the source its line is counted in (lines), when
// that is at hand: a place put back in a newer source is followed there from it (lineNow).
interface ReadingPlace {
  line: number;
  off: number;
  key?: string;
  lines?: readonly string[];
}
// What documents reads of the Markdown surface's drawn document and writes into it (markdown/state.ts MARKDOWN_VIEW):
// which document is drawn and from which source, the line read now and the line count, the source asked for and the
// line to come back to once it is drawn.
interface MarkdownReading {
  readonly doc: string | null;
  readonly shown: string | null;
  readonly mtime: number | null;
  asked: number | null;
  readonly at: number;
  readonly lines: readonly string[];
  want: ReadingPlace | null;
}
// A document drawn in the browser from its source (markdown/view.ts; a text document uses the same machinery).
interface MarkdownSurface {
  /** The drawn document's state, read and written in place. */
  reading(): MarkdownReading;
  /** Reads the source and draws the document again. */
  build(): void;
  /** Draws a document shown as its lines for want of the parser's code, once that code can be had. */
  retryParser(): Promise<void>;
  /** Shows a tree image rewritten on disk. */
  checkTreeImages(): Promise<number>;
  /** The line at the reading area's top and how far it stands below it, or null. */
  readingAnchor(): ReadingPlace | null;
  /** The phone's position button for a drawn document: its name, lines and accessible name. */
  positionLabel(
    doc: string,
    line: number,
    lineCount: number,
    multi: boolean,
    wide: boolean,
  ): { name: string; pages: string; label: string };
  /** Hides the page-only controls for a drawn document, and says why. */
  showHint(): void;
  /** The line elements of the source lines first to last. */
  lineLeaves(first: number, last: number): HTMLElement[];
  /** Brings line elements into view. */
  showLines(elements: HTMLElement[]): void;
}
let MARKDOWN_SURFACE: MarkdownSurface | null = null;
// Registers the Markdown surface; js/main.ts calls it once.
function setMarkdownSurface(surface: MarkdownSurface) {
  MARKDOWN_SURFACE = surface;
}
// The registered Markdown surface; throws before setMarkdownSurface() has run.
function markdownSurface(): MarkdownSurface {
  if (!MARKDOWN_SURFACE) throw new Error('setMarkdownSurface() has not run: documents has no Markdown surface');
  return MARKDOWN_SURFACE;
}

// What documents writes into the changes view before it opens (revisions/flow.ts REVISION_VIEW): the range to paint
// and the pin it was opened for.
interface ChangesWanted {
  /** The viewer-wide mode, even while a manuscript is temporarily visible. */
  readonly requested: boolean;
  want: { base: string; top: string } | null;
  target: RevTarget | null;
}
// The changes view ([변경 보기], revisions/flow.ts): which view shows, and its commit list.
interface ChangesView {
  /** The view's wanted range and pin, written in place. */
  wanted(): ChangesWanted;
  /** Shows the manuscript or the changes view. */
  setMode(mode: string, leaving?: 'tab'): void;
  /** Reads the open document's commits again. */
  load(): void;
}
let CHANGES_VIEW: ChangesView | null = null;
// Registers the changes view; js/main.ts calls it once.
function setChangesView(view: ChangesView) {
  CHANGES_VIEW = view;
}
// The registered changes view; throws before setChangesView() has run.
function changesView(): ChangesView {
  if (!CHANGES_VIEW) throw new Error('setChangesView() has not run: documents has no changes view');
  return CHANGES_VIEW;
}

// The work in progress on the page (composer/flow-draft.ts, composer/flow-repick.ts, composer/flow-pick.ts,
// pins/flow-edit.ts, pins/flow-reply.ts): what a switch keeps, drops or brings back, and what a reload would lose.
interface DocumentWork {
  /** Keeps the composer's draft for the document being left. */
  parkDraft(): void;
  /** Brings this tab's kept draft back. */
  restoreDraft(): void;
  /** Opens the draft kept for the document now open. */
  openDraft(): void;
  /** Ends a pin's re-placing. */
  cancelRepick(): void;
  /** Ends the selection and closes the composer; clearNote drops its note too. */
  cancelSelection(clearNote: boolean): void;
  /** Drop a displayed or pending translation when the PDF build no longer matches. */
  syncSelectionTranslation(): void;
  /** Whether the open edit card holds a change not saved. */
  editDirty(): boolean;
  /** Closes the edit card. */
  cancelEdit(): void;
  /** Asks again for the source lines whose read got no answer; for when the server answers again. */
  readUnreadLines(): void;
  /** The text field of a reply box. */
  replyNote(reply: ReplyBox): HTMLTextAreaElement;
}
let DOCUMENT_WORK: DocumentWork | null = null;
// Registers the work in progress; js/main.ts calls it once.
function setDocumentWork(work: DocumentWork) {
  DOCUMENT_WORK = work;
}
// The registered work in progress; throws before setDocumentWork() has run.
function documentWork(): DocumentWork {
  if (!DOCUMENT_WORK) throw new Error('setDocumentWork() has not run: documents cannot reach the drafts and edits');
  return DOCUMENT_WORK;
}

// The open document's pins (pins/flow-list.ts): reading them, the list and their marks on the page.
interface DocumentPins {
  /** Reads the pins; whether the read applied. */
  load(): Promise<boolean>;
  /** Draws the pin list. */
  draw(): void;
  /** Draws the pins' marks on the document. */
  marks(): void;
}
let DOCUMENT_PINS: DocumentPins | null = null;
// Registers the pins; js/main.ts calls it once.
function setDocumentPins(pins: DocumentPins) {
  DOCUMENT_PINS = pins;
}
// The registered pins; throws before setDocumentPins() has run.
function documentPins(): DocumentPins {
  if (!DOCUMENT_PINS) throw new Error('setDocumentPins() has not run: documents has no pins to read or draw');
  return DOCUMENT_PINS;
}

// The events addressed to the viewer (pins/flow-notification.ts), which the light poll carries: whether notifications
// are on, the poll's query for them, what the poll answered, the cursor of the last one said, and a pin link.
interface PinNotifications {
  /** Whether browser notifications are on on this device. */
  on(): boolean;
  /** The light poll's query for the events since the cursor. */
  query(): string;
  /** Says the events a light poll's meta carries. */
  handle(meta: PolledMeta): void;
  /** The cursor of the last event said, or null when this device has none. */
  cursor(): number | null;
  /** Opens a pin of a document, as a link to it does; restore brings it back from the Trash. */
  openFromLink(doc: unknown, pin: unknown, restore?: unknown): Promise<void>;
}
let PIN_NOTIFICATIONS: PinNotifications | null = null;
// Registers the notifications and pin links; js/main.ts calls it once.
function setPinNotifications(notifications: PinNotifications) {
  PIN_NOTIFICATIONS = notifications;
}
// The registered notifications and pin links; throws before setPinNotifications() has run.
function pinNotifications(): PinNotifications {
  if (!PIN_NOTIFICATIONS) throw new Error('setPinNotifications() has not run: documents cannot say the events');
  return PIN_NOTIFICATIONS;
}

// What the verdict holds while the pages are built again (verdict/flow-line.ts, verdict/view-panel.ts,
// verdict/flow-reason.ts): the reading line's page, and a syllable being composed in a reason field.
interface VerdictHold {
  /** The page under the reading line, 0 when none. */
  readingPage(): number;
  /** Holds the reading line on a page while the pages are built again; 0 lets it go. */
  holdReadingPage(page: number): void;
  /** Whether a syllable is being composed in a reason field. */
  composing(): boolean;
  /** Settles once the syllable being composed has ended. */
  afterComposition(): Promise<void>;
}
let VERDICT_HOLD: VerdictHold | null = null;
// Registers what the verdict holds; js/main.ts calls it once.
function setVerdictHold(hold: VerdictHold) {
  VERDICT_HOLD = hold;
}
// The registered verdict hold; throws before setVerdictHold() has run.
function verdictHold(): VerdictHold {
  if (!VERDICT_HOLD) throw new Error('setVerdictHold() has not run: documents cannot hold the reading line');
  return VERDICT_HOLD;
}

// The pins queued while cut off (offline/flow.ts OFF, offlineFlush): how many wait and are held back, and their send.
interface OfflineQueue {
  /** How many pins wait to be sent. */
  queued(): number;
  /** How many of them are held back. */
  held(): number;
  /** Sends the queued pins. */
  flush(): Promise<void>;
}
let OFFLINE_QUEUE: OfflineQueue | null = null;
// Registers the queued pins; js/main.ts calls it once.
function setOfflineQueue(queue: OfflineQueue) {
  OFFLINE_QUEUE = queue;
}
// The registered queued pins; throws before setOfflineQueue() has run.
function offlineQueue(): OfflineQueue {
  if (!OFFLINE_QUEUE) throw new Error('setOfflineQueue() has not run: documents has no queued pins');
  return OFFLINE_QUEUE;
}

// A tab or update notice can start the same switch that redraws the tabs and checks for further updates.
interface DocumentNavigation {
  /** Opens a document chosen from an update notice. */
  open(doc: string): Promise<void>;
  /** Opens a document chosen as a tab (a shortcut in the documents popover): between the documents of a linked
   * translation pair, at the pair place of the reading point. */
  openTab(doc: string): Promise<void>;
}
let DOCUMENT_NAVIGATION: DocumentNavigation | null = null;
function setDocumentNavigation(navigation: DocumentNavigation) {
  DOCUMENT_NAVIGATION = navigation;
}
function documentNavigation(): DocumentNavigation {
  if (!DOCUMENT_NAVIGATION) throw new Error('setDocumentNavigation() has not run: documents cannot open a document');
  return DOCUMENT_NAVIGATION;
}
// The side pane (split/flow.ts) shows a document of the instance beside the open one: the light poll tells it that the
// documents' builds and sources were noted, so it draws its own document again once that one changed.
interface SplitPane {
  /** The Changes view hides the side pane, so its pending PDF search must end. */
  releaseSearch(): void;
  /** The light poll noted the documents' builds and sources (noteOtherDocs). */
  docsNoted(): void;
  /** The document links were drawn again (drawDocTabs): the document on screen, a document's translation pair or the
   * connection may have changed, which the side pane's head follows. */
  docsDrawn(): void;
  /** The document the side pane shows: null while it is closed, undefined before it boots (setHash keeps the
   * address's own then, for the boot to open). */
  sideDoc(): string | null | undefined;
  /** The address changed by hand or by a history step (followHash): the pane shows the side document it names first,
   * so the main pane's switch, which writes the address, keeps that one. */
  addressChanged(): void;
}
let SPLIT_PANE: SplitPane | null = null;
function setSplitPane(pane: SplitPane) {
  SPLIT_PANE = pane;
}
function splitPane(): SplitPane {
  if (!SPLIT_PANE) throw new Error('setSplitPane() has not run: documents has no side pane to tell');
  return SPLIT_PANE;
}
// Where a pair-place request starts on the pages: a point on a page as fractions of it, how far under the PDF pane's
// top it stands (px) and the page's height (px). When x is where the person last pointed rather than the free area's
// middle, middle is that middle (a fraction of the page's width): where the point is asked again when the column
// pointed at has no text at its height.
interface ReadingPoint {
  page: number;
  x: number;
  y: number;
  depth: number;
  pageHeight: number;
  middle?: number;
}
// The translation pair's place on the pages (pdf/view-pair-place.ts): the reading point a switch asks the pair place
// of and its depth, the scroll that brings the answer's place to the depth the reading point stood at, and the flash
// on its boxes.
interface PairPlaces {
  /** The point a third down the free PDF area, across it where the person last pointed (else at its middle), on the
   * page under it; null when no page is there or no build is on screen. */
  readingPoint(): ReadingPoint | null;
  /** How far under the PDF pane's top the reading point stands (px), whether or not a page is under it. */
  readingDepth(): number;
  /** Scrolls the pages so that y (a fraction of the page) of page stands depth px under the PDF pane's top: a glide,
   * or at once when instant (the arrival's own draw). A place height tall (a fraction of the page) that fits the free
   * PDF area is moved from that depth as far as it needs to stand there whole. */
  placeAt(page: number, y: number, depth: number, instant?: boolean, height?: number): void;
  /** Flashes a box over each piece, gone when the flash ends or at the next press. */
  flashBoxes(boxes: MarkPiece[]): void;
}
let PAIR_PLACES: PairPlaces | null = null;
// Registers the pair place on the pages; js/main.ts calls it once.
function setPairPlaces(places: PairPlaces) {
  PAIR_PLACES = places;
}
// The registered pair place; throws before setPairPlaces() has run.
function pairPlaces(): PairPlaces {
  if (!PAIR_PLACES) throw new Error('setPairPlaces() has not run: documents cannot place a pair place on the pages');
  return PAIR_PLACES;
}
export type { ReadingPlace, ReadingPoint };
export {
  pairPlaces,
  setPairPlaces,
  documentNavigation,
  setDocumentNavigation,
  setSplitPane,
  splitPane,
  changesView,
  documentPins,
  documentWork,
  markdownSurface,
  offlineQueue,
  pageNavigation,
  pageSurface,
  pinNotifications,
  setChangesView,
  setDocumentPins,
  setDocumentWork,
  setMarkdownSurface,
  setOfflineQueue,
  setPageNavigation,
  setPageSurface,
  setPinNotifications,
  setVerdictHold,
  verdictHold,
};
