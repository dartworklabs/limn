// ------------------------------------------------ Translation pair: the switches, the card's pair place, the redraws
// A user tab switch between the documents of a linked pair lands on the paragraph that matches the one being read
// (switchDocByTab, docs/handbook/viewer.md §여러 문서 전환); every other switch goes through switchDoc as it is. A row
// of the lag list goes to either of its sides (goToSide), and a pin card's [짝 자리 보기] shows the pin's own lines in
// the other document (showPairPlace). What shows the pair's facts is drawn again when they move: the light poll calls
// refreshPair when a document's pair_rev moves (the link switched, the alignment or the lag list changed) and when the
// connection is lost or back, the browser's network events call it, and so does the answer to a press of the link
// switch (pressPairSwitch).
import { DOC, DOCS, META, META_BY, NAVGEN, OPEN_ALL, REVIEW_ALL, SWITCHSEQ } from '../app/state.ts';
import { VIEW_MODE } from '../app/rules-tables.ts';
import { errText, translate, translateTemplate } from '../platform/i18n.ts';
import { isRefusal } from '../platform/api.ts';
import { $ } from '../platform/dom.ts';
import { lineNote } from '../platform/notices.ts';
import { NOTICE_KIND, NOTICE_LIFE } from '../platform/tables.ts';
import { docInfo, isViewer } from './state.ts';
import { LAG, PAIR_MEMO, PAIR_TOUCHES, forgetPlace, markPairPins, rememberPlace, touchPair } from './state-pair.ts';
import { PAIR_LINK_SOURCE, askPlaceAtPoint, askPlaceOfLines, readPair, setLink } from './api-pair.ts';
import {
  type AskedPlace,
  arrivalDepth,
  arrivalNote,
  departureNote,
  departurePlace,
  lagOfPair,
  landingHolds,
  linkedPartner,
  pairRoles,
  placeHeight,
  placeOnPage,
  pointKey,
  sideRange,
  stayHolds,
} from './rules-pair.ts';
import { changesView, documentPins, pairPlaces, type ReadingPoint } from './state-seams.ts';
import { offlineNow } from './flow-connection.ts';
import { endPendingSwitch, switchDoc } from './flow-switch.ts';
import { loadLag } from './flow-pair-lag.ts';
import { drawDocTabs, multiDoc } from './view-tabs.ts';
import { makePinRoom } from '../layout/flow.ts';

// The source an arrival's note is said under: the next arrival's note takes its place.
const PAIR_ARRIVAL_SOURCE = 'pair-arrival';
// What a switch from the document on screen (leaving) to its linked partner (arriving) asks the pair place with: the
// reading point, the build it is read on and the key its answer is remembered by (rules-pair.ts pointKey).
interface PlaceAsk {
  leaving: string;
  arriving: string;
  point: ReadingPoint;
  build: string;
  key: string;
}
// The pair-place request out: what it asked and its answer to come. A switch or a pointer asking the same key on the
// same document while it is out waits for that answer instead of asking again; once it has come the answer is the
// remembered one (PAIR_MEMO).
let PLACE_ASKING: { ask: PlaceAsk; answer: Promise<PairPlaceAnswer> } | null = null;

// The visit on screen as an answer is held against (rules-pair.ts landingHolds): the switch's count, the navigation's,
// the pair touches, the build on screen and whether the document's pair is linked.
function visitNow(): AskedPlace {
  return {
    seq: SWITCHSEQ,
    navigation: NAVGEN,
    touches: PAIR_TOUCHES,
    build: META ? META.pages_build : '',
    linked: linkedPartner(docInfo(DOC)) !== null,
  };
}
// What a switch to document doc asks the pair place with: null unless doc is the linked partner of the document on
// screen, the connection is up and a page of a build stands under the reading point.
function placeAsk(doc: string | undefined): PlaceAsk | null {
  if (document.body.classList.contains('revision-open')) return null;
  const leaving = DOC,
    entry = docInfo(leaving),
    facts = entry ? entry.pair : undefined;
  if (!leaving || !doc || !facts || !META || linkedPartner(entry) !== doc || offlineNow()) return null;
  const point = pairPlaces().readingPoint(),
    build = META.pages_build;
  return point ? { leaving, arriving: doc, point, build, key: pointKey(point, build, facts.pair_rev) } : null;
}
// The answer to ask: that of the request out for the same key and document, else of a new request (askPlaceAtPoint),
// remembered once it comes (rememberPlace).
function askPlace(ask: PlaceAsk) {
  const out = PLACE_ASKING;
  if (out && out.ask.key === ask.key && out.ask.leaving === ask.leaving) return out.answer;
  const asking = { ask, answer: askPlaceAtPoint(ask.leaving, ask.point, ask.build) };
  PLACE_ASKING = asking;
  asking.answer
    .then(
      (answer) => rememberPlace(ask.key, ask.leaving, answer),
      () => {}, // silent: nothing is remembered, and the next switch or pointer asks again
    )
    .finally(() => {
      if (PLACE_ASKING === asking) PLACE_ASKING = null;
    });
  return asking.answer;
}
// The remembered pair-place answer (PAIR_MEMO) when it was asked by ask's key on its leaving document and - for an
// arriving document whose meta is read already, which a switch draws at once - its place was measured on the build that
// meta shows; null otherwise.
function rememberedPlace(ask: PlaceAsk) {
  const memo = PAIR_MEMO,
    shown = META_BY.get(ask.arriving),
    to = memo ? memo.answer.to : undefined;
  if (!memo || memo.key !== ask.key || memo.doc !== ask.leaving) return null;
  return !shown || !to || to.pdf_build === shown.pages_build ? memo.answer : null;
}
// Brings the arrival to answer's place (placeOnPage) when the answer may still move the view (landingHolds): at once
// when it lands at the arrival's own draw (instant), else in a glide, with the flash on the place's boxes. An answer that gives no
// place, or none on a page, keeps the view while its visit holds (stayHolds). Either says its note (arrivalNote) on the
// status line; an answer that does neither is dropped unsaid.
function arriveAt(ask: PlaceAsk, answer: PairPlaceAnswer, elapsedMs: number, asked: AskedPlace, instant: boolean) {
  const now = visitNow(),
    to = answer.to,
    place = placeOnPage(to);
  if (landingHolds(asked, now, answer, elapsedMs) && to && place) {
    const depth = arrivalDepth(ask.point, ask.build, answer.from);
    pairPlaces().placeAt(place.page, place.y, depth, instant, placeHeight(to));
    pairPlaces().flashBoxes(to.boxes || []);
  } else if (!stayHolds(asked, now, answer, elapsedMs)) return;
  sayArrival(answer);
}
// Says answer's arrival note (arrivalNote) on the status line, in the place of the arrival's note before it.
function sayArrival(answer: PairPlaceAnswer) {
  const note = arrivalNote(answer);
  if (note)
    lineNote(note, NOTICE_KIND.INFO, null, { literal: true, source: PAIR_ARRIVAL_SOURCE, life: NOTICE_LIFE.TIMER });
}
// A user tab switch (a document link, the documents popover, the navigation sheet's documents, the document chooser,
// Ctrl+PgUp/PgDn, Alt+number) to document doc. To the linked partner of the document on screen, with a reading point
// on a build and the connection up (placeAsk), it lands on the pair place of that point (§9 같은 문단으로 전환);
// otherwise it is switchDoc as it is. A remembered answer for the point now that gives a place (rememberedPlace) makes
// the first draw the pair place. Without one the remembered spot is drawn first, exactly as switchDoc draws it, and
// the pair place is asked then: its answer moves the view only while it holds (arriveAt) - within PAIR_TIMING.waitMs
// of the switch, in the visit drawn, with no input since, measured on the build on screen and the link still on. One
// that comes before the draw (a document whose meta is still being read) lands at the draw.
// The document on screen asked for while another is on its way ends that switch (endPendingSwitch).
async function switchDocByTab(doc: string | undefined): Promise<void> {
  if (doc === DOC) {
    endPendingSwitch();
    return;
  }
  const ask = placeAsk(doc);
  if (!ask) {
    await switchDoc(doc, { keepMode: true });
    return;
  }
  const memo = rememberedPlace(ask);
  let came = memo && memo.level !== 'none' && memo.to && !memo.to.place_error ? { answer: memo, elapsedMs: 0 } : null,
    asked: AskedPlace | null = null;
  // The touches counted when the switch started: input while an uncached document's meta is read counts too.
  const remembered = came !== null,
    touches = PAIR_TOUCHES,
    switching = switchDoc(ask.arriving, {
      keepMode: true,
      retry: () => void switchDocByTab(doc),
      arrive: () => {
        asked = { ...visitNow(), touches };
        if (came) arriveAt(ask, came.answer, came.elapsedMs, asked, true);
      },
    });
  if (!remembered) {
    const started = performance.now();
    askPlace(ask).then(
      (answer) => {
        came = { answer, elapsedMs: performance.now() - started };
        if (asked) arriveAt(ask, answer, came.elapsedMs, asked, false);
      },
      () => {}, // silent: the switch stays at the remembered spot
    );
  }
  await switching;
}
// Ctrl+PgUp/PgDn: the document step places away from the one on screen in DOCS order, round the ends, as a tab switch.
function cycleDoc(step: number) {
  if (!multiDoc()) return;
  const index = DOCS.findIndex((entry) => entry.key === DOC);
  switchDocByTab(DOCS[(index + step + DOCS.length) % DOCS.length].key);
}
// A pointer or the focus reaching the link of the linked partner of the document on screen (in the row, the documents
// popover or the navigation sheet's documents) asks the pair place of the reading point ahead (askPlace), so the switch
// the link may start finds it remembered; nothing is asked when a switch would not ask (placeAsk) or the answer is
// remembered already.
function askAhead(event: Event) {
  const control = event.target instanceof HTMLElement && event.target.matches('[data-act=doc]') ? event.target : null,
    ask = control ? placeAsk(control.dataset.doc) : null;
  if (ask && !rememberedPlace(ask)) void askPlace(ask);
}
for (const list of [$('#doc-links'), $('#doc-pop-list'), $('#ns-docs-list')]) {
  list.addEventListener('pointerenter', askAhead, true);
  list.addEventListener('focusin', askAhead);
}
// The person's own wheel, press, touch or key counts a pair touch (touchPair): a pair place asked before it no longer
// moves the view. Scrolls the pages make themselves are no input and do not count.
for (const eventType of ['wheel', 'pointerdown', 'touchstart', 'keydown'])
  document.addEventListener(eventType, touchPair, { capture: true, passive: true });

// How many presses that land a place in the main pane were made - a lag row's side and a card's [짝 자리 보기]
// alike -: the answer to one that a later press of either replaced is dropped.
let PLACE_PRESSES = 0;
// Shows the manuscript when the changes view covers it (it would hide the place a press lands on), as a switch does.
function showManuscript() {
  if (document.body.classList.contains('revision-open')) changesView().setMode(VIEW_MODE.MANUSCRIPT);
}
// Goes to one side of a lag row on document doc: asks doc's own place of the side's line range (sideRange) - its first
// range, or the one line it stands after or before when it has none -, then switches to doc and puts that place at the
// reading depth, at once on the arrival's draw or in a glide on the document on screen, beside the list the row was
// pressed in (makePinRoom), flashing its boxes only when the side has a range (the answer for a neighbouring line describes the block next to the place). A place that does
// not print on the build on screen, or an answer with none, still goes to doc and says why (departureNote). The answer
// is dropped when another press, switch or navigation came while it was out; a failed request (said by api()) goes
// nowhere, and a side with no line at all just switches.
async function goToSide(doc: string, side: LagSide) {
  const range = sideRange(side),
    press = ++PLACE_PRESSES,
    seq = SWITCHSEQ,
    navigation = NAVGEN;
  if (!range) {
    await switchDoc(doc);
    return;
  }
  let answer: PairPlaceAnswer;
  try {
    answer = await askPlaceOfLines(doc, range);
  } catch (error) {
    return; // said by api()
  }
  if (press !== PLACE_PRESSES || seq !== SWITCHSEQ || navigation !== NAVGEN) return;
  const land = (instant: boolean) => {
    const build = META ? META.pages_build : '',
      place = departurePlace(answer, build),
      note = departureNote(answer, build);
    if (place) {
      const height = placeHeight(answer.from);
      pairPlaces().placeAt(place.page, place.y, pairPlaces().readingDepth(), instant, height);
      if (side.ranges.length) pairPlaces().flashBoxes(place.boxes);
    }
    if (note)
      lineNote(note, NOTICE_KIND.INFO, null, { literal: true, source: PAIR_ARRIVAL_SOURCE, life: NOTICE_LIFE.TIMER });
  };
  makePinRoom();
  if (doc === DOC) {
    showManuscript();
    land(false);
  } else await switchDoc(doc, { arrive: () => land(true) });
}
// A press on row `index` of the lag list: its source side (act 'lag-go') or its translation side ('lag-pair'), each on
// its own document of the pair on screen (goToSide). Nothing is asked while the connection is lost or when the row is
// not one of the list of that pair.
function pressLagRow(act: string | undefined, index: number) {
  const doc = DOC,
    entry = docInfo(doc),
    facts = entry && entry.pair,
    row = LAG.rows[index];
  if (!doc || !facts || !row || offlineNow() || !lagOfPair(LAG.doc, doc, facts)) return;
  const roles = pairRoles(doc, facts);
  if (act === 'lag-go') void goToSide(roles.source, row.source);
  else if (act === 'lag-pair') void goToSide(roles.translation, row.translation);
}

// The [짝 자리 보기] requests out, by the pin's document and lines: a press on a pin whose request is out sends nothing
// and waits for that answer, even from a button the list drew again meanwhile.
const PIN_PLACES_OUT = new Map<string, Promise<PairPlaceAnswer>>();
// Shows answer's place (placeOnPage) in the document on screen: it stands depth px under the PDF pane's top - at once when the
// arrival's own draw shows it (instant), else in a glide - and its boxes flash, when the answer gives a place on a page
// of the build on screen. Its note says why there is none, or that the place is a whole group or section (sayArrival).
function landPinPlace(answer: PairPlaceAnswer, depth: number, instant: boolean) {
  const to = answer.to,
    place = placeOnPage(to);
  if (answer.level !== 'none' && to && !to.place_error && place && META && to.pdf_build === META.pages_build) {
    pairPlaces().placeAt(place.page, place.y, depth, instant, placeHeight(to));
    pairPlaces().flashBoxes(to.boxes || []);
  }
  sayArrival(answer);
}
// A card's [짝 자리 보기] (button) on lines range of document doc, whose pair place lies in document partner (spec §9
// 핀 카드): asks where those lines stand in partner (askPlaceOfLines, a line request), the button aria-busy meanwhile,
// then shows partner with that place at the reading depth (the reading point's, a third down the free PDF area),
// flashed (landPinPlace) - through a switch (switchDoc), whose first draw shows it, or on the pages as they stand when
// partner is on screen already (the list of every document shows the partner's pin). An answer with no place (level
// none) or none on a page (to.place_error) still shows partner and says why. An answer that comes after another press,
// a switch or a history traversal shows nothing and says nothing. Nothing is asked while the connection is lost
// (offlineNow); a press on a pin whose request is out asks nothing more and takes that answer as its own, the latest
// press as any other.
async function showPairPlace(doc: string, range: PairRange, partner: string, button: HTMLElement | null = null) {
  if (offlineNow()) return;
  const out = [doc, range.file, range.lo, range.hi].join('\u0001'),
    press = ++PLACE_PRESSES,
    seq = SWITCHSEQ,
    navigation = NAVGEN,
    pressPoint = pairPlaces().readingPoint();
  let asking = PIN_PLACES_OUT.get(out);
  if (!asking) {
    const request = askPlaceOfLines(doc, range),
      done = () => {
        if (PIN_PLACES_OUT.get(out) === request) PIN_PLACES_OUT.delete(out);
      };
    PIN_PLACES_OUT.set(out, request);
    request.then(done, done);
    asking = request;
  }
  if (button) button.setAttribute('aria-busy', 'true');
  let answer: PairPlaceAnswer;
  try {
    answer = await asking;
  } catch (error) {
    return; // said by api() (a request that got no answer or an error status): the view stays
  } finally {
    if (button) button.removeAttribute('aria-busy');
  }
  if (press !== PLACE_PRESSES || seq !== SWITCHSEQ || navigation !== NAVGEN) return;
  // The reading depth as the pages stand when the place is shown; the press's when no page is under the point then.
  const land = (instant: boolean) => {
    const point = pairPlaces().readingPoint() || pressPoint;
    landPinPlace(answer, point ? point.depth : 0, instant);
  };
  makePinRoom();
  if (partner === DOC) {
    showManuscript();
    land(false);
  } else await switchDoc(partner, { arrive: () => land(true) });
}

// Redraws what shows the pair's facts: the link switch wherever it stands (drawDocTabs places it in the row, the
// documents popover and the navigation sheet), the lag section, whose list is read again from the start when the
// pair_rev moved (loadLag), and the pin list when a pin has a pair place - its card's [짝 자리 보기] cannot be pressed
// while the connection is lost (pairPress). The pins are read again by the poll itself.
function refreshPair() {
  drawDocTabs();
  void loadLag(true);
  if (OPEN_ALL.some((pin) => !!pin.pair) || REVIEW_ALL.some((pin) => !!pin.pair)) documentPins().draw();
}
window.addEventListener('online', refreshPair);
window.addEventListener('offline', refreshPair);

// Keeps facts as document doc's pair, and the values the pair shares (its link, who switched it and when, its lag
// list's state and its revision) on the partner's entry, whose switch and tab switch would otherwise go by the old link
// until the next light poll: the remembered pair place is forgotten and a pair touch counted. The pins follow at that
// poll, which reads them again (markPairPins): it sees the new pair_rev already kept, so no moved one of its own.
function keepPair(doc: string, facts: PairFacts) {
  const entry = docInfo(doc),
    partner = docInfo(facts.doc);
  if (entry) entry.pair = facts;
  if (partner && partner.pair && partner.pair.doc === doc) partner.pair = { ...facts, doc, role: partner.pair.role };
  forgetPlace();
  touchPair();
  markPairPins(true);
}
// Whether a press of the link switch is waiting for its answer: another press sends nothing until it comes.
let PAIR_PRESS = false;
// The link switch's press on document doc: turns its pair's link the other way (setLink) and draws the answer. A 500
// (pins_md_not_written) did switch it: that is said and the pair read again to show the new value. A 403 or 503 changed
// nothing: the status line says why, and the switch stays as it was. Nothing is sent for the viewer role, while the
// connection is lost (offlineNow) or while a press is waiting.
async function pressPairSwitch(doc: string) {
  const entry = docInfo(doc),
    facts = entry && entry.pair;
  if (!facts || PAIR_PRESS || isViewer() || offlineNow()) return;
  PAIR_PRESS = true;
  try {
    const answer = await setLink(doc, !facts.linked);
    if (!isRefusal(answer)) keepPair(doc, answer);
    else if (answer.reason === 'pins_md_not_written') {
      lineNote(errText(answer), NOTICE_KIND.WARN, null, { literal: true, source: PAIR_LINK_SOURCE });
      keepPair(doc, (await readPair(doc, 0)).pair);
    } else
      lineNote(
        translateTemplate('{what} 실패', { what: translate('번역 짝 연결 바꾸기') }) + ' — ' + errText(answer),
        NOTICE_KIND.ERR,
        null,
        { literal: true, source: PAIR_LINK_SOURCE },
      );
  } catch (error) {
    // said by api() (a request that got no answer); a pair read again that failed is left to the next light poll
  } finally {
    PAIR_PRESS = false;
    refreshPair();
  }
}

export { cycleDoc, refreshPair, pressLagRow, pressPairSwitch, showPairPlace, switchDocByTab };
