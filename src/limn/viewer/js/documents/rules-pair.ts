// ------------------------------------------------ Translation pair: pure decisions
// A document of a translation pair (docs/handbook/viewer.md §여러 문서 전환): the server answers where a place of one
// document stands in the other (GET /api/pair-place) and which source paragraphs are ahead of their translation
// (GET /api/pair). These decide whether an answer may still move the view, what note an arrival shows and how the lag
// list and the link switch read; nothing here reads the page or asks the server.
import { translate, translateTemplate } from '../platform/i18n.ts';
import { readableHead } from './rules-pair-head.ts';

// How long a tab switch waits for the pair place before it stays at the remembered spot (ms), and where the reading
// point stands in the pane (a fraction of its height from the top).
const PAIR_TIMING = Object.freeze({ waitMs: 250, pointDepth: 1 / 3 });
// How far apart a place and its box's top may be measured and still be one place (a fraction of the page's height).
const SAME_TOP = 0.01;

// The visit a pair-place request was made in, and the one when its answer comes: the switch's own count (seq), the
// navigation count, the pair touches (a press or a poll that moved the pair), the build on screen and the link.
interface AskedPlace {
  seq: number;
  navigation: number;
  touches: number;
  build: string;
  linked: boolean;
}

// The arrival note of an answer that gives no place (level none), by its reason.
const PLACE_NONE_NOTE: Readonly<Record<NonNullable<PairPlaceAnswer['reason']>, string>> = Object.freeze({
  unlinked: '연결이 꺼져 있어 기억한 자리로 왔습니다',
  pdf_build_gone: '빌드가 바뀌어 짝 자리를 찾지 못했습니다',
  no_text_here: '이 자리에서 본문 줄을 찾지 못했습니다',
  no_source_here: '이 자리의 원고 줄을 찾지 못했습니다',
  source_unreadable: '원고 파일을 읽지 못했습니다',
  pair_too_large: '원고가 커서 짝을 맞추지 못했습니다',
});
// The arrival note of a place whose arriving side has no page (to.place_error).
const ARRIVAL_ERROR_NOTE: Readonly<Record<NonNullable<PairSide['place_error']>, string>> = Object.freeze({
  no_build: '짝 문서에 빌드가 없어 기억한 자리로 왔습니다',
  not_in_build: '짝 자리가 빌드에 없어 기억한 자리로 왔습니다',
});
// The note of a list row that goes to its own document's side when that side has no page (from.place_error).
const DEPARTURE_ERROR_NOTE: Readonly<Record<NonNullable<PairSide['place_error']>, string>> = Object.freeze({
  no_build: '빌드가 없어 기억한 자리로 왔습니다',
  not_in_build: '그 자리가 빌드에 없어 기억한 자리로 왔습니다',
});
// The arrival note of a place found only as a whole group or section (§9 구간(절)); a block needs none.
const LEVEL_NOTE: Readonly<Partial<Record<PairPlaceAnswer['level'], string>>> = Object.freeze({
  group: '짝 문단을 가리지 못해 구간 첫머리로 왔습니다',
  section: '짝 문단을 가리지 못해 절 첫머리로 왔습니다',
});
// Why a row is in the lag list, as its badge says it (§9).
const LAG_WHY_TEXT: Readonly<Record<LagRow['why'], string>> = Object.freeze({
  changed: '원문 바뀜',
  untranslated: '번역 없음',
  source_removed: '원문에서 지워짐',
  unsure: '가리지 못함',
});
// The word a lag row of a whole group or section adds to its row (§9 구간(절)); a block row needs none.
const LAG_LEVEL_TEXT: Readonly<Partial<Record<LagRow['level'], string>>> = Object.freeze({
  group: '구간',
  section: '절',
});
// Why a pair's lag list is unavailable (GET /api/pair lag_error), as the section head says it.
const LAG_ERROR_TEXT: Readonly<Record<string, string>> = Object.freeze({
  no_git: 'git 저장소가 아님',
  git_failed: 'git 이력을 읽지 못함',
  timeout: '시간 초과',
  too_much_history: '이력이 너무 김',
  pair_too_large: '원고가 너무 큼',
});

// The partner document's key of a document entry in a translation pair, linked or not; null for an entry in no pair.
// Pure.
function partnerOf(entry: DocEntry | null) {
  return entry && entry.pair ? entry.pair.doc : null;
}
// The partner document's key while the pair's link is on; null otherwise. Pure.
function linkedPartner(entry: DocEntry | null) {
  return entry && entry.pair && entry.pair.linked ? entry.pair.doc : null;
}
// The key a pair-place answer for a point is remembered by: its page, x and y rounded to 3 places, its middle so
// rounded (or '-' for a point with none: the answer may come from asking there, api-pair.ts askPlaceAtPoint), the build
// it was asked on and the pair's revision. Pure.
function pointKey(point: { page: number; x: number; y: number; middle?: number }, build: string, pairRevision: string) {
  const middle = point.middle === undefined ? '-' : point.middle.toFixed(3);
  return [point.page, point.x.toFixed(3), point.y.toFixed(3), middle, build, pairRevision].join(' ');
}
// Whether an answer to a pair-place request asked in visit `asked` still speaks to visit `now`, elapsedMs after the
// request: it came inside the wait, and the switch, the navigation and the pair touches are the ones it was asked in.
// Pure.
function visitHolds(asked: AskedPlace, now: AskedPlace, elapsedMs: number) {
  return (
    elapsedMs <= PAIR_TIMING.waitMs &&
    now.seq === asked.seq &&
    now.navigation === asked.navigation &&
    now.touches === asked.touches
  );
}
// Whether an answer to a pair-place request asked in visit `asked` may still move the view of visit `now`, elapsedMs
// after the request: the visit holds (visitHolds), it was measured on the build now on screen, the link is still on,
// and it gives a place with a page. Pure.
function landingHolds(asked: AskedPlace, now: AskedPlace, answer: PairPlaceAnswer, elapsedMs: number) {
  const to = answer.to;
  return (
    visitHolds(asked, now, elapsedMs) &&
    to !== undefined &&
    now.build === to.pdf_build &&
    now.linked &&
    answer.level !== 'none' &&
    !to.place_error
  );
}
// Whether an answer that gives no place to go to - level none, or an arriving side with no page (to.place_error) - is
// still said in visit `now` (arrivalNote) while the view stays: the visit it was asked in holds (visitHolds). Pure.
function stayHolds(asked: AskedPlace, now: AskedPlace, answer: PairPlaceAnswer, elapsedMs: number) {
  return visitHolds(asked, now, elapsedMs) && (answer.level === 'none' || !!(answer.to && answer.to.place_error));
}
// Where a side's place stands on its pages: its page and y - where its first range starts to print (spec §4) -,
// unless the side is one range none of whose boxes is on that page: a float the build carried to a later page leaves
// its first line's record behind, so the place is its first box's page and top. With more ranges a box elsewhere can
// be a later range's (a first range too long to mark gives none), and a box on the page keeps the first line's place,
// as a range running into the next column can hold a box above it. null for a side with no page. Pure.
function placeOnPage(side: PairSide | undefined) {
  if (!side || typeof side.page !== 'number' || typeof side.y !== 'number') return null;
  const boxes = side.boxes || [],
    page = side.page;
  if (side.ranges.length !== 1 || !boxes.length || boxes.some((box) => box.page === page)) return { page, y: side.y };
  return { page: boxes[0].page, y: boxes[0].frac[1] };
}
// How tall a side's place is, as a fraction of its page: from the place (placeOnPage) to the foot of the one box the
// side takes, when that box starts there - a figure with its caption, a paragraph on one page; 0 for a side of several
// boxes, or whose place is not its box's top. Pure.
function placeHeight(side: PairSide | undefined) {
  const place = placeOnPage(side),
    boxes = (side && side.boxes) || [];
  if (!place || boxes.length !== 1 || boxes[0].page !== place.page) return 0;
  const [, top, , height] = boxes[0].frac;
  return Math.abs(top - place.y) > SAME_TOP ? 0 : Math.max(0, top + height - place.y);
}
// The depth (px) at which a place height px tall stands whole between top and bottom, as near to depth as that goes;
// depth itself for a place too tall to be seen whole there, or of no known height. Pure.
function wholeDepth(depth: number, height: number, top: number, bottom: number) {
  if (height <= 0 || height > bottom - top) return depth;
  return Math.min(Math.max(depth, top), bottom - height);
}
// How far under the PDF pane's top an arriving place stands (px): as far from the reading point's depth as the leaving
// block's place (from, placeOnPage) stood from the point, when from was measured on the point's page and on the build
// the point was read on (build); else at the point's own depth. Pure.
function arrivalDepth(
  point: { page: number; y: number; depth: number; pageHeight: number },
  build: string,
  from: PairSide | undefined,
) {
  const place = placeOnPage(from);
  if (!from || !place || place.page !== point.page || from.pdf_build !== build) return point.depth;
  return point.depth + (place.y - point.y) * point.pageHeight;
}
// The note an arrival shows for answer: why no place was given, why the arriving side has no page, or that the place is
// a whole group or section; null for a block. Pure.
function arrivalNote(answer: PairPlaceAnswer) {
  if (answer.level === 'none') return answer.reason ? translate(PLACE_NONE_NOTE[answer.reason]) : null;
  const error = answer.to ? answer.to.place_error : undefined;
  if (error) return translate(ARRIVAL_ERROR_NOTE[error]);
  const note = LEVEL_NOTE[answer.level];
  return note ? translate(note) : null;
}
// The note of a list row that goes to its own side (from) when it does not land there: the side has no page
// (from.place_error) or - given the build on screen, build - was measured on another build, or the answer gives no
// place at all (level none, by its reason); null when it lands. Pure.
function departureNote(answer: PairPlaceAnswer, build?: string) {
  const from = answer.from,
    error = from ? from.place_error : undefined;
  if (error) return translate(DEPARTURE_ERROR_NOTE[error]);
  if (!from) return answer.level === 'none' && answer.reason ? translate(PLACE_NONE_NOTE[answer.reason]) : null;
  if (build !== undefined && typeof from.page === 'number' && from.pdf_build !== build)
    return translate(DEPARTURE_ERROR_NOTE.not_in_build);
  return null;
}
// Where a list row's own side (from) lands on build `build`, the build on screen: its page and y (placeOnPage) and the
// boxes its range takes, when it was measured on that build; null when it has no page there. Pure.
function departurePlace(answer: PairPlaceAnswer, build: string) {
  const from = answer.from;
  if (!from || from.place_error || from.pdf_build !== build) return null;
  const place = placeOnPage(from);
  return place ? { page: place.page, y: place.y, boxes: from.boxes || [] } : null;
}
// The line range a side of a lag row is asked by (GET /api/pair-place): its first range, or - for a side with none -
// the one line it stands after, else before; null for a side with neither. Pure.
function sideRange(side: LagSide): PairRange | null {
  if (side.ranges.length) return side.ranges[0];
  const line = side.after || side.before;
  return line ? { file: line.file, lo: line.line, hi: line.line } : null;
}
// The keys of a pair's source and translation documents, seen from document doc, whose pair is facts. Pure.
function pairRoles(doc: string, facts: PairFacts) {
  return facts.role === 'source' ? { source: doc, translation: facts.doc } : { source: facts.doc, translation: doc };
}
// Whether a lag list read for document `listed` is the list of document doc's pair (facts): read for doc or for its
// partner. Pure.
function lagOfPair(listed: string, doc: string, facts: PairFacts) {
  return listed === doc || listed === facts.doc;
}
// Whether a lag list (the document it was read for and the pair revision it was read at) is the list of document doc's
// pair now: that pair's (lagOfPair), at the revision the pair has now. Pure.
function lagCurrent(list: { doc: string; revision: string }, doc: string, facts: PairFacts) {
  return lagOfPair(list.doc, doc, facts) && list.revision === facts.pair_rev;
}
// A lag row's reason as its badge says it. Pure.
function lagWhyText(why: LagRow['why']) {
  return translate(LAG_WHY_TEXT[why]);
}
// The word a lag row's level adds to it: 구간 for a group, 절 for a section, null for a block. Pure.
function lagLevelText(level: LagRow['level']) {
  const word = LAG_LEVEL_TEXT[level];
  return word ? translate(word) : null;
}
// What a lag row is titled by: the words of the source side's head (rules-pair-head.ts readableHead); without them,
// where the source side stands, by its file's name - its first range, or the line it stands after or before -; null for
// a side with none of these. Pure.
function lagTitle(side: LagSide) {
  const words = side.head ? readableHead(side.head) : '';
  if (words) return words;
  const fileName = (file: string) => file.slice(file.lastIndexOf('/') + 1),
    range = side.ranges[0];
  if (range) {
    const lines =
      range.lo === range.hi
        ? translateTemplate('{lo}줄', { lo: range.lo })
        : translateTemplate('{lo}–{hi}줄', { lo: range.lo, hi: range.hi });
    return fileName(range.file) + ' ' + lines;
  }
  if (side.after) return fileName(side.after.file) + ' ' + translateTemplate('{line}줄 뒤', { line: side.after.line });
  if (side.before)
    return fileName(side.before.file) + ' ' + translateTemplate('{line}줄 앞', { line: side.before.line });
  return null;
}
// The day a lag row's translation side was last committed (YYYY-MM-DD of since.at), or that it is not committed yet.
// Pure.
function lagDate(since: LagSince | null) {
  return since ? since.at.slice(0, 10) : translate('커밋 전');
}
// What the lag section head shows beside its name: the count while the list is ready, else a word for a list being
// computed or one that cannot be (with its reason, lag_error, when it is a known one); neither while the link is off.
// Pure.
function lagHead(facts: PairFacts, error: string | null) {
  if (facts.lag_state === 'ready') return { count: facts.lag_n, say: null };
  if (facts.lag_state === 'pending') return { count: null, say: translate('계산 중') };
  if (facts.lag_state === 'unavailable') {
    const reason = error !== null && Object.hasOwn(LAG_ERROR_TEXT, error) ? LAG_ERROR_TEXT[error] : null;
    const say = reason
      ? translateTemplate('확인 불가({reason})', { reason: translate(reason) })
      : translate('확인 불가');
    return { count: null, say };
  }
  return { count: null, say: null };
}
// The link switch's tip: who switched it and when (at: facts.at as the screen says a time), that it was on from the
// start, or that the link file cannot be read; a viewer is also told it cannot change it. Pure.
function switchTip(facts: PairFacts, viewer: boolean, at: string) {
  let tip: string;
  if (facts.link_error) tip = translate('연결 꺼짐(연결 상태 파일을 읽지 못함)');
  else if (facts.by && facts.at) {
    const values = { name: facts.by.name, at };
    tip = facts.linked
      ? translateTemplate('{name}님이 {at}에 켰습니다', values)
      : translateTemplate('{name}님이 {at}에 껐습니다', values);
  } else tip = facts.linked ? translate('처음부터 켜져 있습니다') : translate('연결 꺼짐');
  return viewer ? tip + ' · ' + translate('보기 권한은 바꿀 수 없습니다') : tip;
}
// Whether the lag section shows: the link is on and its list is being computed, cannot be, or holds rows. Pure.
function sectionShown(facts: PairFacts | null) {
  if (!facts || !facts.linked) return false;
  if (facts.lag_state === 'pending' || facts.lag_state === 'unavailable') return true;
  return facts.lag_state === 'ready' && facts.lag_n !== null && facts.lag_n > 0;
}

export {
  PAIR_TIMING,
  partnerOf,
  linkedPartner,
  pointKey,
  visitHolds,
  landingHolds,
  stayHolds,
  placeHeight,
  placeOnPage,
  arrivalDepth,
  arrivalNote,
  departureNote,
  departurePlace,
  sideRange,
  pairRoles,
  lagOfPair,
  lagCurrent,
  lagWhyText,
  lagLevelText,
  lagTitle,
  lagDate,
  lagHead,
  switchTip,
  sectionShown,
  wholeDepth,
};
export type { AskedPlace };
