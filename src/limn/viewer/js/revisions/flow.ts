// ------------------------------------------------ The changes view (docs/handbook/viewer.md §변경 보기)
import { at, own } from '../platform/base.ts';
import { DOC, LAYOUT, META, SWITCHSEQ, findAnyPin, paragraphWords } from '../app/state.ts';
import { reviewClose, sameReviewClose, type ReviewClose } from '../app/rules-pins.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { errText, serverLines, translateTemplate, translate } from '../platform/i18n.ts';
import { api, isApiError, isRefusal } from '../platform/api.ts';
import { lineNote } from '../platform/notices.ts';
import { NOTICE_HOST, NOTICE_KIND, isRecord } from '../platform/tables.ts';
import { drawNavigationView, switchDoc } from '../documents/flow-switch.ts';
import { splitPane } from '../documents/state-seams.ts';
import { drawPos, drawTabHints } from '../documents/view-tabs.ts';
import { POINT_PX, boundScale } from '../pdf/view-pages.ts';
import { HAS_SOUND_DECODER, PDFJS_VERSION, importPdfLibrary } from '../pdf/flow-open.ts';
import { VECTOR_PDF } from '../pdf/state-vector.ts';
import { updateSectionStrip } from '../pdf/view-outline.ts';
import { scheduleVectorDraw } from '../pdf/view-draw.ts';
import { searchOffer } from '../pdf/flow.ts';
import {
  setRevisionZoomRatio,
  disposeRevisionZoom,
  drawRevisionZoom,
  mountRevisionPdf,
  resizeRevisionPdf,
  revisionPdfActive,
} from './input.ts';
import { setSide } from '../layout/flow.ts';
import { pastPlace, pinPlace } from '../pdf/view-figure.ts';
import { flashPairBoxes, placeAtDepth } from '../pdf/view-pair-place.ts';
import { isPiece } from '../pdf/rules-geometry.ts';
import {
  RENDERED_COMPARE,
  clearRenderedCompare,
  drawCompareNavigator,
  isDrawnFromMarkdown,
  restateCompareStatus,
  showRenderedCompare,
} from './view-rendered-compare.ts';
import { keepSpot, returnToSpot } from '../documents/flow-rebuild.ts';
import { $, $$, findElement, findAll, findMaybe, focusHold } from '../platform/dom.ts';
import { sourceOk } from '../platform/notices.ts';
import { roveSegment } from '../platform/segments.ts';
import {
  DIFF_FORMAT,
  LAYOUT_MODE,
  OVERLAY_SIDE,
  RANGE_MODE,
  REVISION_STATE,
  SCOPE_MODE,
  SEEN_STATE,
  VIEW_MODE,
} from '../app/rules-tables.ts';
import {
  isMarkdownDoc,
  isParagraphDoc,
  documentTreePath,
  docInfo,
  withDocQuery,
  isRegion,
  pdoc,
  REVISION_PAGE,
} from '../documents/state.ts';
import { markHitSides } from '../pdf/view-badges.ts';
import {
  REVISION_VIEW,
  revisionPinFor,
  revisionKey,
  revisionCurrent,
  openSeen,
  seenFailed,
  seenAnswered,
  beginRevisionComparison,
  setRevisionRows,
  appendRevisionRows,
  replaceRevisionOverlay,
  chooseRevisionSide,
  rememberRangeCommits,
  countRevisionRange,
  takeWantedRange,
  takeReturnDocument,
  advanceRevisionVisit,
  chooseSingleRevision,
  openRevisionTarget,
  keepRevisionSource,
  rememberRevisionMode,
  clearRevisionTarget,
  forgetRevisionRows,
  expandRevisionRows,
  markRevisionSourceLoaded,
  chooseRevisionFormat,
  setRevisionOther,
  setRevisionPdfKey,
  setRevisionHistoryAvailable,
  chooseRevisionRange,
  pickRevisionPartner,
  setRevisionRangeSummary,
  setRevisionPinScope,
} from './state.ts';
import { COMPARISON_PDF, releaseComparisonPdf, setComparisonLoading, setComparisonDocument } from './state-pdf.ts';
import { drawPinGuide, drawPinGuideActions, isPinFileUnshown } from './view-pin-guide.ts';
import { pinFileIndex, touchesPin } from './rules-diff.ts';
import { renderRevisionDiff, revisionFiles } from './view-source-diff.ts';
import { renderParagraphDiff, withoutWords } from './view-paragraph-diff.ts';
// What rangeSummary reads of GET /api/revision-diff with a base: the two ends, the commits and files between them, the
// merge base when the base was on another line, and whether the diff was cut.
interface RevisionDiffAnswer {
  id?: string;
  base?: string;
  merge_base?: string;
  commits?: number;
  files?: unknown[];
  truncated?: boolean;
}
// A pin's view of a commit (docs/handbook/viewer.md §변경 보기). REVISION_VIEW.scope is the source diff's scope object
// ({mode:'pin'|'commit', source, hunks, other, ...}). COMPARISON_SCOPE is the comparison PDF's toggle - the whole
// commit or only this pin's hunks (whole), whether the pin owns only part of the commit (partial), whether the pin-only
// build failed and the whole commit is shown instead (fallback).
const COMPARISON_SCOPE = { whole: false, partial: false, fallback: false };

// the commits [변경 보기] picks a pin's commit among - the server resolves a close_ref among the same
const REVISION_RECENT = 12;
const REVISION_PHONE_ROWS = 5; // rows the phone's list shows before [더 보기]
let HISTORY_READ = 0; // the last read of the commit list: an earlier one's answer is dropped
let SOURCE_READ = ''; // the source diff on its way (visit and comparison): its tab pressed again waits for that one
/** Whether the document on screen has no comparison PDF: latexdiff compares LaTeX only. */
function lacksComparisonPdf() {
  return isMarkdownDoc() || isParagraphDoc();
}
/** A patch drawn as the document on screen is read: a HWP or Word document's as its changed paragraphs, any other's as
 * numbered lines. A changed paragraph leads to its place on the pages only while the newest commit is shown, since the
 * pages are never an older one's. */
function drawPatch(patch: string) {
  if (!isParagraphDoc()) return renderRevisionDiff(patch);
  const { target, commit, rows } = REVISION_VIEW;
  return renderParagraphDiff(patch, {
    neighbours: true,
    pin: target && !target.past && target.lo && target.hi ? { lo: target.lo, hi: target.hi } : null,
    reachable: commit === rows[0]?.id,
  });
}
function renderRevisionFile() {
  const choice = $('#revision-file').value,
    index = Number(choice);
  setHtml(
    $('#revision-diff'),
    drawPatch(
      choice === 'all'
        ? REVISION_VIEW.whole
        : (REVISION_VIEW.files[index] && REVISION_VIEW.files[index].text) || REVISION_VIEW.whole,
    ),
  );
}
/** Show the file a person chose, the pin's lines marked in it as when the diff opened. */
function chooseRevisionFile() {
  renderRevisionFile();
  if (REVISION_VIEW.target) highlightPinLines(REVISION_VIEW.target);
}
// The fields of GET /api/revision-diff?pin='s scope (limn.revisions.scope scope_payload) the rest of the commit is drawn
// from; the patch and its truncation come only in mode pin.
type RevisionOtherScope = { mode: string; other: number; other_diff?: string; other_truncated?: boolean };
/** The sentence that follows a patch the server cut. */
function cutSentence() {
  return (
    '\n\n' + translate(paragraphWords('변경 내용이 커서 앞부분만 표시했습니다. 저장소에서 전체 diff를 확인하세요.'))
  );
}
// The rest of the commit, folded under one control. Hidden when the pin owns the whole commit or the view is not a
// pin's.
function drawRevisionOther(scope: RevisionOtherScope | null) {
  const toggle = $('#revision-other-toggle'),
    rest = $('#revision-other');
  rest.hidden = true;
  rest.replaceChildren();
  toggle.setAttribute('aria-expanded', 'false');
  setRevisionOther(
    scope && scope.mode === SCOPE_MODE.PIN
      ? String(scope.other_diff || '') + (scope.other_truncated ? cutSentence() : '')
      : '',
  );
  toggle.hidden = !REVISION_VIEW.other;
  if (scope && REVISION_VIEW.other)
    findElement(toggle, 'span', HTMLSpanElement).textContent = translateTemplate('이 커밋의 다른 변경 {n}곳', {
      n: scope.other,
    });
}
function toggleRevisionOther() {
  const toggle = $('#revision-other-toggle'),
    rest = $('#revision-other'),
    open = toggle.getAttribute('aria-expanded') !== 'true';
  toggle.setAttribute('aria-expanded', String(open));
  rest.hidden = !open;
  if (open && !rest.firstChild) setHtml(rest, drawPatch(REVISION_VIEW.other));
}
// [커밋 전체 비교]: shown only for the PDF of a pin that owns part of the commit, and not after a fallback (there is
// nothing to switch to).
function syncRevisionWhole() {
  const button = $('#revision-whole');
  button.hidden = !(
    REVISION_VIEW.format === DIFF_FORMAT.PDF &&
    revisionPinFor(REVISION_VIEW.commit) &&
    COMPARISON_SCOPE.partial &&
    !COMPARISON_SCOPE.fallback
  );
  button.setAttribute('aria-pressed', String(COMPARISON_SCOPE.whole));
}
function setRevisionWhole(on: boolean) {
  COMPARISON_SCOPE.whole = !!on;
  advanceRevisionVisit();
  setRevisionPdfKey('');
  clearRevisionPdf();
  $('#revision-warning').hidden = true;
  setRevisionFormat(DIFF_FORMAT.PDF);
}
// Releases the comparison's rendering and PDF.js resources on a new visit or a change of scope.
function clearRevisionPdf() {
  $('#revision-info').hidden = true;
  disposeRevisionZoom();
  releaseComparisonPdf();
  $('#revision-pdf').replaceChildren();
}
// The format a document's changes show for the one asked (docs/handbook/viewer.md §변경 보기): the source diff when
// asked; a document drawn from Markdown (drawn) its rendered compare otherwise; the source diff always for another
// document with no comparison PDF (source: one the browser draws, a text document); otherwise a figure document's
// overlay of two builds, and a LaTeX document's comparison PDF - never the overlay. Pure.
function revisionFormatFor(asked: string | undefined, figure: boolean, source: boolean, drawn: boolean) {
  if (asked === DIFF_FORMAT.SOURCE) return DIFF_FORMAT.SOURCE;
  if (drawn && !figure) return DIFF_FORMAT.RENDERED;
  return source && !figure ? DIFF_FORMAT.SOURCE : figure ? DIFF_FORMAT.OVERLAY : DIFF_FORMAT.PDF;
}
// Shows REVISION_VIEW.format: the pressed tab, the pane, [이전 | 지금] with the overlay, and the overlay's status line
// on a figure document (its source diff has none). Loads nothing.
function drawRevisionFormat() {
  const summary = findElement($('#revision-controls'), '.revision-summary', HTMLButtonElement);
  summary.setAttribute('aria-expanded', 'false');
  summary.setAttribute('aria-label', translate('비교 정보'));
  summary.dataset.tip = translate('비교 정보');
  $('#revision-pdf-tab').setAttribute('aria-pressed', String(REVISION_VIEW.format === DIFF_FORMAT.PDF));
  $('#revision-overlay-tab').setAttribute('aria-pressed', String(REVISION_VIEW.format === DIFF_FORMAT.OVERLAY));
  $('#revision-source-tab').setAttribute('aria-pressed', String(REVISION_VIEW.format === DIFF_FORMAT.SOURCE));
  $('#revision-rendered-tab').setAttribute('aria-pressed', String(REVISION_VIEW.format === DIFF_FORMAT.RENDERED));
  $('#revision-rendered').hidden = REVISION_VIEW.format !== DIFF_FORMAT.RENDERED;
  drawCompareNavigator();
  $('#revision-view').dataset.format = REVISION_VIEW.format;
  $('#revision-pdf').hidden = REVISION_VIEW.format !== DIFF_FORMAT.PDF;
  $('#revision-source').hidden = REVISION_VIEW.format !== DIFF_FORMAT.SOURCE;
  $('#revision-overlay').hidden = $('#revision-side').hidden = REVISION_VIEW.format !== DIFF_FORMAT.OVERLAY;
  if (COMPARISON_PDF.summary && !$('#revision-info').hidden)
    $('#revision-status').textContent = REVISION_VIEW.format === DIFF_FORMAT.PDF ? COMPARISON_PDF.summary : '';
  if (REVISION_VIEW.overlay)
    $('#revision-status').textContent =
      REVISION_VIEW.format === DIFF_FORMAT.OVERLAY ? overlayStatus(REVISION_VIEW.overlay) : '';
  if (REVISION_VIEW.format === DIFF_FORMAT.SOURCE && REVISION_VIEW.base && REVISION_VIEW.sourceCommit === revisionKey())
    $('#revision-status').textContent = REVISION_VIEW.rangeLine;
}
/** Reads the source diff of the range on screen beside its rendered compare, unless it is read already: the range's
 * list painting and its last-seen count come with that answer. */
function readRangeCounts() {
  if (REVISION_VIEW.base && REVISION_VIEW.sourceCommit !== revisionKey())
    loadRevisionSource(REVISION_VIEW.commit, REVISION_VIEW.seq, DOC);
}
// Switches the format shown, keeping the comparison's scale for the selected commit.
function setRevisionFormat(format: string | undefined) {
  chooseRevisionFormat(revisionFormatFor(format, !!REVISION_VIEW.overlay, lacksComparisonPdf(), isDrawnFromMarkdown()));
  drawRevisionFormat();
  if (REVISION_VIEW.format === DIFF_FORMAT.RENDERED && REVISION_VIEW.commit) {
    if (RENDERED_COMPARE.key !== revisionKey())
      showRenderedCompare(REVISION_VIEW.commit, REVISION_VIEW.base, REVISION_VIEW.seq, DOC);
    else $('#revision-status').textContent = RENDERED_COMPARE.line;
    readRangeCounts();
  }
  if (REVISION_VIEW.format === DIFF_FORMAT.SOURCE && !REVISION_VIEW.base && isDrawnFromMarkdown())
    $('#revision-status').textContent = '';
  if (
    REVISION_VIEW.format === DIFF_FORMAT.SOURCE &&
    REVISION_VIEW.commit &&
    REVISION_VIEW.sourceCommit !== revisionKey()
  )
    loadRevisionSource(REVISION_VIEW.commit, REVISION_VIEW.seq, DOC);
  // The comparison PDF is built only when that format is viewed - [변경 보기] and a range go straight to the source
  // diff, so neither spends a latexdiff build.
  if (REVISION_VIEW.format === DIFF_FORMAT.PDF && REVISION_VIEW.commit && REVISION_VIEW.pdfCommit !== revisionKey()) {
    setRevisionPdfKey(revisionKey());
    $('#revision-status').textContent = '비교 PDF 상태를 확인하는 중입니다.';
    loadRevisionPdf(REVISION_VIEW.commit, REVISION_VIEW.seq, DOC);
  }
  syncRevisionWhole();
  drawRevisionZoom();
  if (revisionPdfActive()) resizeRevisionPdf();
  if (REVISION_VIEW.format === DIFF_FORMAT.OVERLAY && REVISION_VIEW.target) scrollOverlayTo(REVISION_VIEW.target.page);
  if (REVISION_VIEW.target) drawPinGuide();
}
/** Show the manuscript or the changes view, ending searches on hidden pages and updating navigation.
 * Leaving the changes view forgets its target pin and redraws the pages, measuring hit areas for marks
 * drawn while the pages were hidden. */
function setViewMode(mode: string | undefined, leaving?: 'tab') {
  const revisions = mode === VIEW_MODE.REVISIONS;
  rememberRevisionMode(revisions, leaving);
  if (!revisions && document.body.classList.contains('revision-open')) leaveRevisions();
  // the pages are still drawn: keep the spot the way back returns to
  if (revisions && !document.body.classList.contains('revision-open')) keepSpot();
  document.body.classList.toggle('revision-open', revisions);
  if (revisions) splitPane().releaseSearch();
  $('#view-manuscript').setAttribute('aria-pressed', String(!revisions));
  $('#view-revisions').setAttribute('aria-pressed', String(revisions));
  if (!revisions) {
    clearRevisionTarget();
    clearRenderedCompare();
    sourceOk(HISTORY_SOURCE); // its [다시 시도] reads for this view
  }
  if (revisions) loadRevisions();
  else {
    advanceRevisionVisit();
    clearRevisionPdf();
    setRevisionOverlay(null);
    $('#revision-pin').hidden = true;
    drawPinGuideActions();
    boundScale();
    returnToSpot();
    if (VECTOR_PDF.doc) scheduleVectorDraw(0);
    updateSectionStrip();
    markHitSides();
  }
  drawNavigationView();
  drawTabHints();
  drawPos();
  searchOffer(); // the changes view has no search
}
function revisionQuery(query: string, doc: string | null) {
  return withDocQuery(query + (isDrawnFromMarkdown() ? '&images=1' : ''), doc);
}

// What the message of a history that could not be read again is keyed by.
const HISTORY_SOURCE = 'revisions';
// Reads the document's recent commits into the changes view. Without history (not Git, a view-only PDF, no recent
// commit, or more history files than the server names one by one: reason too_many_files) the one reason line stays and
// the unusable [변경 PDF] [소스 diff] and the comparison note are hidden; a pin's guide line stays. A figure document's
// answer carries its two builds (overlay): its [겹쳐 보기] takes the place of [변경 PDF] and opens first, with or
// without history; its [소스 diff] shows only with history.
//
// Read again while it is open (a new build), the view keeps what is on screen until the answer comes, and after it when
// that is still the comparison to show: its place, zoom and folds stay, and only the list is drawn anew. The commit or
// range chosen meanwhile is the one kept, and a failure is said on the status line. A pin or an update message that
// asks for its own commit, and another document, start the view afresh.
async function loadRevisions() {
  const docKey = DOC,
    list = $('#revision-list'),
    out = $('#revision-diff'),
    target = REVISION_VIEW.target,
    again = REVISION_VIEW.rowsDoc === docKey && REVISION_VIEW.rows.length > 0 && (!target || !!target.commit),
    stay = again && !REVISION_VIEW.want,
    seq = stay ? REVISION_VIEW.seq : advanceRevisionVisit(),
    read = ++HISTORY_READ;
  const startAfresh = () => {
    clearRevisionPdf();
    list.hidden = false;
    list.textContent = '최근 변경사항을 읽는 중입니다.';
    out.textContent = '';
  };
  if (!stay) startAfresh();
  if (!again) {
    // A slow or failed history read must not leave the previous document's actions on screen.
    delete $('#revision-view').dataset.format;
    $('#revision-range').hidden = true;
    $('#revision-controls').hidden = true;
    $('#revision-commits').hidden = true;
    $('#revision-note').hidden = true;
    $('#revision-warning').hidden = true;
    $('#revision-status').textContent = '';
    $('#revision-file-row').hidden = true;
    drawRevisionOther(null);
  }
  if (!stay) {
    for (const box of [out, $('#revision-other')]) box.classList.toggle('pd', isParagraphDoc());
    $('#revision-pin').hidden = !target;
    if (target) drawPinGuide('변경사항을 읽는 중입니다.');
    else drawPinGuideActions();
  }
  let data;
  try {
    data = (
      await api('GET /api/revisions', {
        query: revisionQuery('?limit=' + REVISION_PAGE, docKey),
        what: '변경사항 읽기',
        where: NOTICE_HOST.LINE,
        source: HISTORY_SOURCE,
        retry: () => {
          if (document.body.classList.contains('revision-open')) void loadRevisions();
        },
        silent: !stay,
      })
    ).data;
  } catch (error) {
    // the reader is back in the manuscript: a list that did not come concerns nothing on screen
    if (!document.body.classList.contains('revision-open')) sourceOk(HISTORY_SOURCE);
    else if (!stay && seq === REVISION_VIEW.seq) list.textContent = '변경사항을 읽지 못했습니다.';
    return;
  }
  if (read !== HISTORY_READ || docKey !== DOC) return;
  if (stay ? REVISION_VIEW.rowsDoc !== docKey : seq !== REVISION_VIEW.seq) return;
  const rows: RevisionRow[] = data.available ? data.revisions : [],
    kept = REVISION_VIEW.range;
  if (stay && !rows.length) {
    advanceRevisionVisit();
    startAfresh();
  }
  setRevisionRows(rows, docKey, !!data.more, again, !!data.images_limited);
  if (!again || !REVISION_VIEW.seen || REVISION_VIEW.seenState !== SEEN_STATE.OK)
    openSeen(seenRecordOf(docKey || ''), rows);
  setRevisionHistoryAvailable(!!data.available && rows.length > 0);
  setRevisionOverlay(data.overlay || null);
  const isFigure = !!REVISION_VIEW.overlay;
  if (!stay || isFigure) {
    // a LaTeX document after a figure leaves the overlay; a Markdown one opens its rendered compare, a text, HWP or Word
    // one its source diff
    chooseRevisionFormat(
      revisionFormatFor(REVISION_VIEW.format, isFigure, lacksComparisonPdf(), isDrawnFromMarkdown()),
    );
    drawRevisionFormat();
  }
  $('#revision-controls').hidden = !REVISION_VIEW.history && !isFigure;
  $('#revision-note').hidden = !REVISION_VIEW.history;
  // a HWP or Word document's paragraphs are compared in one way: there is no form to choose
  findElement($('#revision-controls'), '.revision-formats', HTMLElement).hidden = isParagraphDoc();
  $('#revision-pdf-tab').hidden = isFigure || lacksComparisonPdf();
  $('#revision-overlay-tab').hidden = !isFigure;
  $('#revision-source-tab').hidden = !REVISION_VIEW.history;
  $('#revision-rendered-tab').hidden = !REVISION_VIEW.history || !isDrawnFromMarkdown();
  if (!data.available) {
    list.textContent =
      data.reason === 'too_many_files'
        ? translateTemplate('이 문서는 이력 파일이 {n}개를 넘어 Git 변경사항을 볼 수 없습니다.', { n: data.limit })
        : '이 문서의 Git 변경사항을 볼 수 없습니다.';
    drawRange();
    if (isFigure) {
      setRevisionFormat(DIFF_FORMAT.OVERLAY);
      return;
    }
    if (target)
      drawPinGuide(
        target.region
          ? '보기 전용 PDF 문서의 핀이라 Git 변경사항이 없습니다 — 고친 곳은 LaTeX 문서(본문 등)의 변경사항에서 찾으세요.'
          : '이 문서는 Git 이력을 읽을 수 없어(Git 저장소가 아니거나 경로가 밖) 핀 자리를 변경과 맞출 수 없습니다.',
      );
    return;
  }
  if (!rows.length) {
    list.textContent = '이 문서의 최근 변경사항이 없습니다.';
    drawRange();
    if (isFigure) setRevisionFormat(DIFF_FORMAT.OVERLAY);
    else if (target) drawPinGuide('이 문서의 최근 변경사항이 없습니다.');
    return;
  }
  list.hidden = true;
  list.textContent = '';
  // A pin's commit is picked by the server's rule over the same window (api.md §두 커밋 사이): a hash anywhere in it, a
  // PR number or the lines in its first rows.
  if (target && !stay) {
    if (REVISION_VIEW.seenState === SEEN_STATE.PENDING) resolveSeen(docKey || '', rows[0].id);
    const pick = await pickRevisionFor(target, seq, docKey);
    if (seq !== REVISION_VIEW.seq || docKey !== DOC || REVISION_VIEW.target !== target) return;
    target.commit = pick.id;
    target.via = pick.via;
    target.hit = pick.hit;
    chooseSingleRevision(pick.id);
    // a figure's lines and pictures are both exact: its overlay opens first; a LaTeX pin's lines exist only in the
    // source diff, and a Markdown pin's own hunks too - its [그린 비교] beside it compares the whole commit (ADR-0031
    // D6)
    if (isFigure) showRevision(pick.id, DIFF_FORMAT.OVERLAY);
    else showRevision(pick.id, DIFF_FORMAT.SOURCE);
    drawRange();
    return;
  }
  // Opened by a document's update message (documents/flow-updates.ts openUpdateRange): the commits it named - after the
  // last seen one (base) up to the newest it named (top; the newest row without one) - as a range in the source diff,
  // the list painting what the server says the range holds. Commits above top (the checkout ahead of the shown build,
  // one come since) stay out, also when the list is read again for a new build: the range keeps the message's base and
  // its end (endSet).
  const want = takeWantedRange();
  if (want && want.base && !isFigure) {
    const at = (id: string) => rows.findIndex((row) => row.id === id || row.id.startsWith(id)),
      baseAt = at(want.base),
      topAt = want.top ? at(want.top) : 0;
    const top = topAt >= 0 ? rows[topAt].id : want.top,
      base = baseAt >= 0 ? rows[baseAt].id : want.base;
    if (top !== base && !(baseAt >= 0 && topAt > baseAt)) {
      showRange({
        mode: RANGE_MODE.FROM,
        start: baseAt > 0 && baseAt > topAt ? rows[baseAt - 1].id : top,
        end: top,
        endSet: true,
        base,
      });
      return;
    }
  }
  // The same document read again while the view is open (a new build) keeps the range shown, moved to the newest commit
  // unless its end was chosen (endSet: pressed, or named by an update message); a range comes back in its source diff,
  // so a new build never starts its comparison PDF (only [변경 PDF] does). A message's range is its base and end,
  // whatever page of rows is read: thirty newer commits push its start off the first page, and the server still
  // compares them while they are in its history window (else its refusal shows). A pin's commit may be a merge the list
  // leaves out.
  const held =
    (kept.mode === RANGE_MODE.FROM && !!kept.base && kept.endSet) ||
    (kept.mode === RANGE_MODE.ONE && !!target && kept.start === target.commit);
  if (again && (held || REVISION_VIEW.rows.some((row) => row.id === kept.start))) {
    if (
      (REVISION_VIEW.seenState === SEEN_STATE.OK || REVISION_VIEW.seenState === SEEN_STATE.PENDING) &&
      kept.mode !== RANGE_MODE.LAST
    )
      resolveSeen(docKey || '', rows[0].id);
    const range = kept.mode === RANGE_MODE.ONE ? kept : { ...kept, end: kept.endSet ? kept.end : rows[0].id };
    if (stay && isShown(range)) {
      if (REVISION_VIEW.format === DIFF_FORMAT.RENDERED) readRangeCounts();
      drawRange();
    } else showRange(range, REVISION_VIEW.format);
    return;
  }
  if (REVISION_VIEW.seenState === SEEN_STATE.PENDING && !isFigure) {
    showRange(rangeMode(rows, REVISION_VIEW.range, RANGE_MODE.LAST));
    return;
  }
  if (REVISION_VIEW.seenState === SEEN_STATE.PENDING) resolveSeen(docKey || '', rows[0].id);
  const id = rows.some((row) => row.id === REVISION_VIEW.commit) ? REVISION_VIEW.commit : rows[0].id;
  chooseSingleRevision(id);
  showRevision(id, isFigure ? DIFF_FORMAT.OVERLAY : undefined);
  drawRange();
}
// ------------------------------------------------ Comparing two commits (docs/handbook/viewer.md §변경 보기)
// A row opens one change. Only an explicit comparison supplies an anchor. Rows are newest
// first in Git topology order, so either selection order gives the same two snapshots.
function rangePress(rows: { id: string }[], anchor: string, id: string): RevRange {
  const first = rows.findIndex((row) => row.id === anchor);
  const second = rows.findIndex((row) => row.id === id);
  if (first < 0 || second < 0 || first === second) return { mode: RANGE_MODE.ONE, start: id, end: id, endSet: false };
  const base = first > second ? anchor : id;
  return { mode: RANGE_MODE.FROM, start: base, base, end: first > second ? id : anchor, endSet: true };
}

// End a comparison at its newer commit or return to the last-seen comparison.
function rangeMode(rows: { id: string }[], range: RevRange, mode: string): RevRange {
  const focus = mode === RANGE_MODE.LAST ? rows[0].id : range.end;
  return { mode, start: focus, end: focus, endSet: false };
}

function rangeRequest(range: RevRange, seen: RevSeen | null): { commit: string; base: string } {
  return { commit: range.end, base: range.mode === RANGE_MODE.LAST && seen ? seen.id : range.base || '' };
}
// The commits the list paints for a request: one commit itself; a range the commits the server's answer names (ids, its
// commit_ids), none while that answer is unknown. Pure.
function paintedIds(request: { commit: string; base: string }, ids: string[] | null): string[] {
  return request.base ? (ids || []).slice() : [request.commit];
}
// The rows of merged lines: those between a merge and its first parent, when that parent is loaded. Pages come in
// ancestry order (the server's --topo-order), so a merged line's commits sit right below their merge; a merge whose
// first parent is not loaded marks nothing. Pure.
function sideRows(rows: { id: string; parents: string[] }[]): Set<string> {
  const out = new Set<string>();
  rows.forEach((row, index) => {
    if (row.parents.length < 2) return;
    const parentAt = rows.findIndex((other) => other.id === row.parents[0]);
    for (let k = index + 1; k < parentAt; k++) out.add(rows[k].id);
  });
  return out;
}
// Whether a range is what the pane on screen shows already, or its comparison is on its way: not one that failed. A
// range's comparison PDF never counts: read again, a range comes back in its source diff.
function isShown(range: RevRange) {
  const request = rangeRequest(range, REVISION_VIEW.seen);
  if (request.commit !== REVISION_VIEW.commit || request.base !== REVISION_VIEW.base) return false;
  if (REVISION_VIEW.format === DIFF_FORMAT.PDF) return !request.base && REVISION_VIEW.pdfCommit === revisionKey();
  if (REVISION_VIEW.format === DIFF_FORMAT.RENDERED) return RENDERED_COMPARE.key === revisionKey();
  return REVISION_VIEW.format !== DIFF_FORMAT.SOURCE || REVISION_VIEW.sourceCommit === revisionKey();
}
// Shows a range: opens what it asks, then draws the picker - a range always in its source diff (its comparison PDF is
// built only when [변경 PDF] is pressed, whatever format was shown), one commit as a list choice always opened (format
// undefined: the comparison PDF of a LaTeX document, the format shown of a figure document). A Markdown document keeps
// the tab shown, for a range too: its rendered compare builds nothing (revisions/view-rendered-compare.ts).
function showRange(range: RevRange, format?: string) {
  chooseRevisionRange(range);
  const request = rangeRequest(range, REVISION_VIEW.seen);
  const drawn = isDrawnFromMarkdown()
    ? REVISION_VIEW.format === DIFF_FORMAT.SOURCE
      ? DIFF_FORMAT.SOURCE
      : DIFF_FORMAT.RENDERED
    : '';
  showRevision(
    request.commit,
    drawn || (request.base ? (format === DIFF_FORMAT.OVERLAY ? format : DIFF_FORMAT.SOURCE) : format),
    request.base,
  );
  drawRange();
}
function pressRevisionRow(id: string | undefined) {
  if (!id) return;
  if (REVISION_VIEW.picking && id === REVISION_VIEW.commit) {
    pickRevisionPartner(false);
    drawRange();
    return;
  }
  showRange(rangePress(REVISION_VIEW.rows, REVISION_VIEW.picking ? REVISION_VIEW.commit : '', id));
}

function setRevisionRange(mode: string | undefined) {
  if (!mode || !REVISION_VIEW.rows.length) return;
  if (mode === RANGE_MODE.FROM) {
    pickRevisionPartner(!REVISION_VIEW.picking);
    drawRange();
    return;
  }
  if (mode !== REVISION_VIEW.range.mode) showRange(rangeMode(REVISION_VIEW.rows, REVISION_VIEW.range, mode));
}

function drawRange() {
  const { rows, picking, base, commit, range, seenState, seenN: seenCount } = REVISION_VIEW;
  const group = $('#revision-range');
  const compare = findElement(group, '[data-range=from]', HTMLButtonElement);
  const done = findElement(group, '[data-range=one]', HTMLButtonElement);
  const last = findElement(group, '[data-range=last]', HTMLButtonElement);
  const note = $('#revision-note');
  const leaving = document.activeElement === done && !base;
  // A pin can open a merge the list leaves out. The server compares two listed commits only, so nothing is offered from it.
  const unlisted = !!commit && !rows.some((row) => row.id === commit);
  compare.hidden = !!base || unlisted || (rows.length < 2 && !REVISION_VIEW.more);
  compare.setAttribute('aria-pressed', String(picking));
  findElement(compare, 'span', HTMLElement).textContent = translate(picking ? '취소' : '다른 커밋과 비교');
  done.hidden = !base;
  note.hidden = !picking && range.mode !== RANGE_MODE.FROM;
  note.textContent = picking ? translate('비교할 커밋을 고르세요') : translate('커밋 두 개 비교 중');
  last.hidden = picking || seenState === SEEN_STATE.NONE || range.mode === RANGE_MODE.FROM;
  group.hidden = !rows.length || [compare, done, note, last].every((part) => part.hidden);
  last.setAttribute('aria-pressed', String(range.mode === RANGE_MODE.LAST));
  last.disabled =
    (seenState !== SEEN_STATE.OK && seenState !== SEEN_STATE.PENDING) ||
    (seenState === SEEN_STATE.OK && seenCount === 0);
  findElement(last, '.lbl', HTMLElement).textContent = translate(
    seenState === SEEN_STATE.GONE
      ? '기록한 커밋을 찾을 수 없음'
      : seenState === SEEN_STATE.OLD
        ? '기록한 커밋이 최근 500개보다 오래됨'
        : '마지막으로 본 뒤',
  );
  findElement(last, '.k', HTMLElement).textContent =
    seenState === SEEN_STATE.OK ? String(seenCount) : seenState === SEEN_STATE.PENDING ? '…' : '';
  renderCommitList();
  if (leaving) compare.focus();
}
// A commit's time as the list shows it: MM-DD HH:MM of its ISO commit time (the committer's own clock), else its date.
function rowWhen(row: RevisionRow) {
  const time = String(row.time || '');
  return /^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(time)
    ? time.slice(5, 10) + ' ' + time.slice(11, 16)
    : String(row.date || '');
}
/** Keep the comparison and its selection intact. On a phone the list reopens above the scrolled comparison. */
function toggleRevisionCommits() {
  if (REVISION_VIEW.picking) {
    pickRevisionPartner(false);
    drawRange();
  }
  const list = $('#revision-commits');
  list.hidden = !list.hidden;
  const toggle = $('#revision-commits-toggle');
  toggle.setAttribute('aria-expanded', String(!list.hidden));
  toggle.dataset.tip = translate(list.hidden ? '커밋 목록 펼치기' : '커밋 목록 접기');
  toggle.setAttribute('aria-label', toggle.dataset.tip);
  if (!list.hidden) $('#revision-body').scrollTop = 0;
}

/** Redraw history while preserving its disclosure, focus and clipboard feedback on commits it still shows.
 * The server's comparison determines the painted rows, while the phone limits how many are visible until [더 보기].
 */
function renderCommitList() {
  const box = $('#revision-commits'),
    list = findElement(box, '.rc-list', HTMLElement),
    rows = REVISION_VIEW.rows,
    seen = REVISION_VIEW.seen;
  const toggle = $('#revision-commits-toggle');
  toggle.hidden = !rows.length;
  box.hidden = toggle.hidden || toggle.getAttribute('aria-expanded') === 'false';
  if (!rows.length) {
    list.replaceChildren();
    return;
  }
  const active = document.activeElement,
    focused = active instanceof HTMLButtonElement && list.contains(active) ? active : null,
    refocus = focused?.dataset.commit ?? focused?.dataset.copy,
    shownBefore = findAll(list, '.rc-entry:not([hidden])', HTMLElement).length;
  // Reuse the controls by full commit ID so pending copy responses and confirmation timers retain their target.
  const copyButtons = new Map(
    findAll(list, '.rc-copy', HTMLButtonElement).map((button) => [button.dataset.copy, button]),
  );
  const inside = new Set(
      paintedIds({ commit: REVISION_VIEW.commit, base: REVISION_VIEW.base }, REVISION_VIEW.rangeIds),
    ),
    side = sideRows(rows),
    fresh = REVISION_VIEW.seenState === SEEN_STATE.OK ? REVISION_VIEW.seenIds : new Set<string>();
  const order = rows.filter((row) => inside.has(row.id)).map((row) => row.id),
    ends = new Set([order[0], order[order.length - 1]]),
    base = REVISION_VIEW.base ? REVISION_VIEW.rangeBase || REVISION_VIEW.base : '';
  const seenAt = REVISION_VIEW.seenState === SEEN_STATE.OK && seen ? rows.findIndex((row) => row.id === seen.id) : -1;
  const cut =
    LAYOUT === LAYOUT_MODE.NARROW && !REVISION_VIEW.listOpen ? Math.min(REVISION_PHONE_ROWS, rows.length) : rows.length;
  const items = rows.map((row, index) => {
    const classes = ['rc-row'];
    const endpoint =
      REVISION_VIEW.picking && row.id === REVISION_VIEW.commit
        ? translate('선택한 버전')
        : REVISION_VIEW.base && row.id === REVISION_VIEW.commit
          ? translate('이후 버전')
          : REVISION_VIEW.base && row.id === REVISION_VIEW.base
            ? translate('이전 버전')
            : '';
    if (inside.has(row.id)) classes.push('in');
    if (ends.has(row.id)) classes.push('end');
    if (row.parents.length > 1) classes.push('merge');
    if (side.has(row.id)) classes.push('side');
    if (row.id === base) classes.push('base');
    if (fresh.has(row.id)) classes.push('new');
    if (index === 0) classes.push('first');
    if (index === rows.length - 1) classes.push('last');
    const line =
      index === seenAt && index > 0
        ? html`<div class="rc-seen" data-i="${index}">${seen && seen.at ? translateTemplate('{when} 여기까지 봄', { when: seen.at }) : translate('여기까지 봄')}</div>`
        : '';
    const short = row.id.slice(0, 7),
      copyLabel = translateTemplate('커밋 해시 복사 · {hash}', { hash: short });
    return html`${line}<div class="rc-entry" data-i="${index}"><button type="button" class="${classes.join(' ')}" data-act="revision-row" data-commit="${row.id}" aria-pressed="${inside.has(row.id)}">\
<span class="rc-rail" aria-hidden="true"><span class="rc-dot"></span></span><span class="rc-txt"><span class="rc-t" translate="no">${row.subject}</span>\
<span class="rc-m"><span class="rc-code" translate="no">${short}</span> · ${row.images_only ? html`<strong>${translate('그림 변경')}</strong> · ` : ''}<span translate="no">${row.author || ''}</span> · ${rowWhen(row)}</span></span>\
${endpoint ? html`<span class="rc-endpoint">${endpoint}</span>` : fresh.has(row.id) ? html`<span class="rc-tag">새로</span>` : ''}</button>\
<button type="button" class="btn-ghost rc-copy" data-copy="${row.id}" aria-label="${copyLabel}" data-tip="${copyLabel}">${lucideIcon('copy')}</button></div>`;
  });
  const more =
    cut < rows.length
      ? translateTemplate('이전 커밋 {n}개 더 보기', { n: rows.length - cut })
      : REVISION_VIEW.more
        ? translate('이전 커밋 더 보기')
        : '';
  setHtml(
    list,
    html`${REVISION_VIEW.imagesLimited ? html`<div class="rc-m">${translate('그림 이력 일부를 확인하지 못했습니다.')}</div>` : ''}${items}\
${more ? html`<button id="revision-more" class="btn-ghost" data-act="revision-more">${lucideIcon('chevron-down')}<span>${more}</span></button>` : ''}`,
  );
  for (const button of findAll(list, '.rc-copy', HTMLButtonElement)) {
    const existing = copyButtons.get(button.dataset.copy);
    if (existing) button.replaceWith(existing);
  }
  for (const element of findAll(list, '[data-i]', HTMLElement)) element.hidden = Number(element.dataset.i) >= cut;
  if (refocus) {
    const attribute = focused?.dataset.commit ? 'data-commit' : 'data-copy';
    const again = findMaybe(list, `button[${attribute}="${CSS.escape(refocus)}"]`, HTMLButtonElement);
    again?.focus({ preventScroll: true });
  } else if (focused?.id === 'revision-more') {
    // the same button, or once it has brought the last page the first commit it brought
    const next =
      findMaybe(list, '#revision-more', HTMLButtonElement) ??
      findMaybe(list, `.rc-entry[data-i="${shownBefore}"] .rc-row`, HTMLButtonElement);
    next?.focus({ preventScroll: true });
  }
}
// [더 보기]: the phone's first press shows every loaded row; after that (and on a wide screen) the next page of the
// history.
async function moreRevisions() {
  if (LAYOUT === LAYOUT_MODE.NARROW && !REVISION_VIEW.listOpen && REVISION_VIEW.rows.length > REVISION_PHONE_ROWS) {
    expandRevisionRows();
    renderCommitList();
    return;
  }
  if (!REVISION_VIEW.more || !REVISION_VIEW.rows.length) return;
  expandRevisionRows();
  if (await moreRows(DOC || '', REVISION_PAGE, () => void moreRevisions())) renderCommitList();
}
// Reads the next page (up to limit rows) of document docKey's window onto REVISION_VIEW.rows; whether it did. Nothing
// when the list is another document's or was replaced meanwhile. A person's press gives retry: its failure is said on
// the status line, with that retry when the server was out of reach.
async function moreRows(docKey: string | null, limit: number, retry?: () => void) {
  if (!REVISION_VIEW.more || !REVISION_VIEW.rows.length) return false;
  const last = REVISION_VIEW.rows[REVISION_VIEW.rows.length - 1].id;
  let data;
  try {
    data = (
      await api('GET /api/revisions', {
        query: revisionQuery('?before=' + encodeURIComponent(last) + '&limit=' + limit, docKey),
        what: '변경사항 읽기',
        where: NOTICE_HOST.LINE,
        retry,
        silent: !retry,
      })
    ).data;
  } catch (error) {
    return false;
  }
  if (
    docKey !== DOC ||
    REVISION_VIEW.rowsDoc !== docKey ||
    !REVISION_VIEW.rows.length ||
    REVISION_VIEW.rows[REVISION_VIEW.rows.length - 1].id !== last
  )
    return false;
  appendRevisionRows(data.revisions || [], !!data.more);
  return true;
}
// ------------------------------------------------ The last-seen commit (docs/handbook/viewer.md §변경 보기)
// This browser's last-seen commit per document (localStorage limnRevSeen: {<doc>:{id, at}}). No server state: another
// browser or device keeps its own. The server says what it is (resolveSeen): how many commits it compares with the
// newest, or that it is no longer in the history. A record is never overwritten until the server has answered for it.
// Every document's record as stored: seenRecordOf reads one, and one it cannot read stays as it is when another is
// written.
function readSeenRecords(): Record<string, unknown> {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(own('limnRevSeen')) || '{}');
    return isRecord(stored) ? stored : {};
  } catch (error) {
    return {};
  }
}
function seenRecordOf(docKey: string): RevSeen | null {
  const record = readSeenRecords()[docKey];
  return isRecord(record) && typeof record.id === 'string' ? { id: record.id, at: String(record.at || '') } : null;
}
// Asks the server about the last-seen commit when the view does not open on its range (a pin's [변경 보기], a figure's
// overlay).
async function resolveSeen(docKey: string, newest: string) {
  const seen = REVISION_VIEW.seen;
  if (!seen) return;
  try {
    const answer = (
      await api('GET /api/revision-diff', {
        query: revisionQuery('?commit=' + encodeURIComponent(newest) + '&base=' + encodeURIComponent(seen.id), docKey),
        what: '변경사항 읽기',
        silent: true,
      })
    ).data;
    if (docKey === DOC && REVISION_VIEW.seen === seen) seenAnswered(answer);
  } catch (error) {
    if (docKey === DOC && REVISION_VIEW.seen === seen) seenFailed(error);
  }
  if (docKey === DOC && REVISION_VIEW.seen === seen) drawRange();
}
// Leaving the changes view (to the manuscript, another document, or closing the page): once the server has answered for
// the record (or there was none), the document's newest loaded commit becomes its last-seen one, with this moment as
// MM-DD HH:MM. A record still being asked about, one the server could not answer for, or one older than the window
// (still in the history, so not to be lost) is kept. The list is forgotten, so coming back starts afresh.
function leaveRevisions() {
  const docKey = REVISION_VIEW.rowsDoc,
    top = REVISION_VIEW.rows[0];
  forgetRevisionRows();
  if (!docKey || !top) return;
  if (
    REVISION_VIEW.seenState === SEEN_STATE.PENDING ||
    REVISION_VIEW.seenState === SEEN_STATE.ERROR ||
    REVISION_VIEW.seenState === SEEN_STATE.OLD
  )
    return;
  const now = new Date(),
    pad = (value: number) => String(value).padStart(2, '0'),
    all = readSeenRecords();
  all[docKey] = {
    id: top.id,
    at: pad(now.getMonth() + 1) + '-' + pad(now.getDate()) + ' ' + pad(now.getHours()) + ':' + pad(now.getMinutes()),
  };
  try {
    localStorage.setItem(own('limnRevSeen'), JSON.stringify(all));
  } catch (error) {}
}
window.addEventListener('pagehide', () => {
  if (document.body.classList.contains('revision-open')) leaveRevisions();
});
// A newly selected commit (or range, from base) starts with fit width. Without a format a LaTeX document shows its
// comparison PDF and a figure document stays in the format it shows (choosing a commit in its source diff keeps the
// source diff).
async function showRevision(id: string, format?: string, base?: string) {
  setRevisionZoomRatio(1);
  beginRevisionComparison(id, base);
  clearRevisionPdf();
  clearRenderedCompare();
  setRevisionPinScope(null);
  COMPARISON_SCOPE.whole = COMPARISON_SCOPE.partial = COMPARISON_SCOPE.fallback = false;
  drawRevisionOther(null);
  $('#revision-list').hidden = true; // a row pressed while the list was read, or after that failed
  $('#revision-diff').textContent = '';
  $('#revision-file-row').hidden = true;
  $('#revision-warning').hidden = true;
  $('#revision-status').textContent = '';
  setRevisionFormat(format || (REVISION_VIEW.overlay ? REVISION_VIEW.format : DIFF_FORMAT.PDF));
}
// ------------------------------------------------ A figure document's overlay (docs/handbook/viewer.md §변경 보기)
// A figure has no comparison PDF: its changes view lays the previous build's page images over the current ones, page by
// page in one box, and [이전 | 지금] (#revision-side) shows one of the two at a time. The images are the page routes'
// own (/pages/<build>/<file>); the two builds come with /api/revisions.

// The overlay's pages: each page of the build on screen paired with the same page of the previous build, as the box
// that holds both ({page, ratio, pt} - pt its width in points) and each image's name and share of that box in percent
// ({name, w, h}; null when that build has no such page). The box is as wide and as tall as the larger of the two, and
// each image keeps its own size from the top left, so a figure that grew or shrank is never stretched to the other.
// Pure.
function overlayPages(overlay: RevisionOverlay) {
  const current = overlay.pages || [],
    previous = overlay.prev_pages || [],
    out: {
      page: number;
      ratio: string;
      pt: number;
      cur: { name: string; w: number; h: number } | null;
      prev: { name: string; w: number; h: number } | null;
    }[] = [];
  for (let i = 0; i < Math.max(current.length, previous.length); i++) {
    const currentPage = current[i],
      previousPage = previous[i];
    const width = Math.max(currentPage ? currentPage.pt_w : 0, previousPage ? previousPage.pt_w : 0),
      height = Math.max(currentPage ? currentPage.pt_h : 0, previousPage ? previousPage.pt_h : 0);
    const share = (image: PageImage | undefined) =>
      image
        ? {
            name: image.name,
            w: Math.round((image.pt_w / width) * 1e4) / 100,
            h: Math.round((image.pt_h / height) * 1e4) / 100,
          }
        : null;
    out.push({
      page: i + 1,
      ratio: width + ' / ' + height,
      pt: width,
      cur: share(currentPage),
      prev: share(previousPage),
    });
  }
  return out;
}
// A build as a person reads it: a page folder name pages-<YYYYmmddHHMMSS>[-<n>] as 'MM-DD HH:MM:SS', with ' (n)' for a
// second build in the same second; any other name as it is. Pure.
function buildStamp(name: string | null | undefined) {
  const text = String(name || ''),
    match = /^pages-\d{4}(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(?:-(\d+))?$/.exec(text);
  return match
    ? match[1] +
        '-' +
        match[2] +
        ' ' +
        match[3] +
        ':' +
        match[4] +
        ':' +
        match[5] +
        (match[6] ? ' (' + match[6] + ')' : '')
    : text;
}
/** The overlay's status line: which two builds it lays one over the other, or that there is no previous build. */
function overlayStatus(overlay: RevisionOverlay) {
  if (!overlay.prev_build)
    return translate('이전 빌드가 없습니다 — 그림을 다시 가져오면 직전 빌드와 겹쳐 볼 수 있습니다.');
  return translateTemplate('직전 빌드 {prev} → 지금 {cur} · {n}쪽 · [이전]·[지금]으로 같은 자리를 바꿔 봅니다', {
    prev: buildStamp(overlay.prev_build),
    cur: buildStamp(overlay.build),
    n: Math.max(overlay.pages.length, overlay.prev_pages.length),
  });
}
// Takes a document's two builds from /api/revisions (null: not a figure document) and draws them anew, the current one
// shown.
function setRevisionOverlay(overlay: RevisionOverlay | null) {
  replaceRevisionOverlay(overlay);
  renderRevisionOverlay();
  drawRevisionSide();
}
// Draws the overlay's pages (overlayPages) into #revision-overlay: per page a box holding the current build's image and
// the previous build's, each at its share of the box; a build without that page has a line saying so in its place. The
// boxes keep their sizes on paper relative to each other (--ov-share) and the widest is at most its print size
// (--ov-cap).
function renderRevisionOverlay() {
  const overlay = REVISION_VIEW.overlay,
    box = $('#revision-overlay');
  box.replaceChildren();
  if (!overlay) return;
  const pages = overlayPages(overlay),
    widest = Math.max(1, ...pages.map((page) => page.pt));
  box.style.setProperty('--ov-cap', Math.round(widest * POINT_PX) + 'px');
  const side = (image: { name: string } | null, build: string | null, className: string, alt: string, none: string) =>
    image && build
      ? html`<img class="${className}" loading="lazy" draggable="false" alt="${alt}" src="${at(withDocQuery('/pages/' + encodeURIComponent(build) + '/' + encodeURIComponent(image.name)))}">`
      : html`<span class="ov-none ${className}">${none}</span>`;
  for (const page of pages) {
    const pageBox = document.createElement('div');
    pageBox.className = 'ov-page';
    pageBox.dataset.page = String(page.page);
    pageBox.style.aspectRatio = page.ratio;
    pageBox.style.setProperty('--ov-share', String(page.pt / widest));
    setHtml(
      pageBox,
      html`${side(page.cur, overlay.build, 'ov-cur', translateTemplate('지금 {page}쪽', { page: page.page }), translate('지금 빌드에 없는 쪽'))}\
${side(page.prev, overlay.prev_build, 'ov-prev', translateTemplate('이전 {page}쪽', { page: page.page }), translate('이전 빌드에 없는 쪽'))}<span class="ov-no">${page.page}</span>`,
    );
    for (const [selector, image] of [
      ['img.ov-cur', page.cur],
      ['img.ov-prev', page.prev],
    ] as const) {
      const img = findMaybe(pageBox, selector, HTMLElement);
      if (img && image) {
        img.style.width = image.w + '%';
        img.style.height = image.h + '%';
      }
    }
    box.appendChild(pageBox);
  }
}
// [이전 | 지금]: the side the overlay shows. [이전] cannot be pressed when there is no previous build.
function drawRevisionSide() {
  const overlay = REVISION_VIEW.overlay,
    none = !overlay || !overlay.prev_build;
  for (const button of findAll(document, '#revision-side [role=radio]', HTMLButtonElement)) {
    const on = button.dataset.side === REVISION_VIEW.side;
    button.setAttribute('aria-checked', String(on));
    button.classList.toggle('on', on);
    button.disabled = none && button.dataset.side === OVERLAY_SIDE.PREV;
  }
  roveSegment($('#revision-side')); // the group's one Tab stop is the side now chosen (platform/segments.ts)
  $('#revision-overlay').dataset.side = REVISION_VIEW.side;
}
// Shows the previous build's pages (side PREV, when there is one) or the current build's.
function setRevisionSide(side: string | undefined) {
  chooseRevisionSide(side);
  drawRevisionSide();
}
// Brings that page of the overlay to the top of its view, once it is laid out ([변경 보기] of a pin on that page).
function scrollOverlayTo(page: number) {
  requestAnimationFrame(() => {
    const box = $('#revision-overlay'),
      pageBox = box.querySelector('.ov-page[data-page="' + page + '"]');
    if (pageBox) box.scrollTop += pageBox.getBoundingClientRect().top - box.getBoundingClientRect().top;
  });
}
async function loadRevisionSource(id: string, seq: number, docKey: string | null) {
  const asked = seq + ' ' + revisionKey(),
    out = $('#revision-diff');
  if (SOURCE_READ === asked) return;
  SOURCE_READ = asked;
  out.textContent = paragraphWords('소스 변경 내용을 읽는 중입니다.');
  $('#revision-file-row').hidden = true;
  const pinTarget = revisionPinFor(id),
    base = REVISION_VIEW.base,
    query = pinTarget ? '&pin=' + pinTarget.id : base ? '&base=' + encodeURIComponent(base) : '';
  try {
    const answer = (
      await api('GET /api/revision-diff', {
        query: revisionQuery('?commit=' + encodeURIComponent(id) + query, docKey),
        what: '변경 내용 읽기',
        silent: true,
      })
    ).data;
    if (!revisionCurrent(seq, docKey, id)) return;
    if (base) {
      setRevisionRangeSummary(rangeSummary(answer));
      if (REVISION_VIEW.format === DIFF_FORMAT.SOURCE) $('#revision-status').textContent = REVISION_VIEW.rangeLine;
      countRevisionRange(answer);
      restateCompareStatus();
      rememberRangeCommits(answer);
      if (REVISION_VIEW.range.mode === RANGE_MODE.LAST && REVISION_VIEW.seen && base === REVISION_VIEW.seen.id)
        seenAnswered(answer);
      drawRange();
    }
    // a pin's own hunks when it owns part of the commit; otherwise the whole commit
    const pinScope = answer.scope && answer.scope.mode === SCOPE_MODE.PIN ? answer.scope : null;
    setRevisionPinScope(answer.scope || null);
    if (pinScope) {
      COMPARISON_SCOPE.partial = true;
      syncRevisionWhole();
    }
    const cut = cutSentence();
    const whole = pinScope
      ? pinScope.diff + (pinScope.truncated ? cut : '')
      : (answer.diff ||
          withoutWords(answer) ||
          translate(
            base
              ? '이 범위에서 표시할 원고 텍스트 변경이 없습니다.'
              : '이 커밋에서 표시할 원고 텍스트 변경이 없습니다.',
          )) + (answer.truncated ? cut : '');
    keepRevisionSource(whole, revisionFiles(pinScope ? pinScope.diff : answer.diff || ''));
    drawRevisionOther(pinScope);
    const select = $('#revision-file');
    setHtml(
      select,
      html`<option value="all">전체 파일</option>${REVISION_VIEW.files.map((file, index) => html`<option value="${index}">${file.name}</option>`)}`,
    );
    select.value = 'all';
    $('#revision-file-row').hidden = REVISION_VIEW.files.length < 2;
    markRevisionSourceLoaded();
    const target = REVISION_VIEW.target,
      fileIndex = target ? pinFileIndex(REVISION_VIEW.files, target.file) : -1;
    if (fileIndex >= 0 && REVISION_VIEW.files.length > 1) select.value = String(fileIndex);
    renderRevisionFile();
    if (target) highlightPinLines(target);
  } catch (error) {
    if (revisionCurrent(seq, docKey, id)) {
      const why = isApiError(error) && error.data ? errText(error.data) : '';
      out.textContent = why
        ? translateTemplate(paragraphWords('소스 변경 내용을 읽지 못했습니다: {error}'), { error: why })
        : translate(paragraphWords('소스 변경 내용을 읽지 못했습니다.'));
      // the last-seen range could not be compared: say why on its segment, and show the newest commit alone instead
      if (
        base &&
        REVISION_VIEW.range.mode === RANGE_MODE.LAST &&
        REVISION_VIEW.seen &&
        base === REVISION_VIEW.seen.id
      ) {
        seenFailed(error);
        if (
          (REVISION_VIEW.seenState === SEEN_STATE.GONE || REVISION_VIEW.seenState === SEEN_STATE.OLD) &&
          REVISION_VIEW.rows.length
        ) {
          const top = REVISION_VIEW.rows[0].id;
          showRange({ mode: RANGE_MODE.ONE, start: top, end: top, endSet: false });
        } else drawRange();
      }
    }
  } finally {
    if (SOURCE_READ === asked) SOURCE_READ = '';
  }
}
// A range's summary on the status line (its source diff): the two ends, the commits and files in it, the merge base
// when the base was on another line, and a warning when the range is wide enough for its comparison PDF to fail (more
// than 60 manuscript files, or a diff cut at the server's limit; a HWP or Word document has no such PDF). answer: the
// /api/revision-diff answer with base.
function rangeSummary(answer: RevisionDiffAnswer) {
  const files = Array.isArray(answer.files) ? answer.files : [];
  let summary = translateTemplate('{base} → {head} · 커밋 {commits}개 · 파일 {files}개', {
    base: String(answer.base || '').slice(0, 8),
    head: String(answer.id || '').slice(0, 8),
    commits: answer.commits,
    files: files.length,
  });
  if (answer.merge_base)
    summary += ' · ' + translateTemplate('공통 조상 {mb}부터 비교', { mb: String(answer.merge_base).slice(0, 8) });
  if ((files.length > 60 || answer.truncated) && !isParagraphDoc())
    summary += ' · ' + translate('범위가 넓어 비교 PDF가 실패할 수 있습니다');
  return summary;
}
// ------------------------------------------------ [변경 보기] (docs/handbook/viewer.md §변경 보기)
// Opens the changes tab from a pin awaiting review or done. The commit chosen: the commit hash (7+ characters) in the
// close-time reference (ref) > the merge of the reference's PR number, else a commit whose subject holds the number >
// among the last REVISION_RECENT commits, the most recent one that touched the pin's file and lines (+-5 lines) > the
// most recent commit. Line matching exists only for the source diff - a line whose new-side line number falls within
// the pin's range is highlighted and scrolled to. The comparison PDF (latexdiff) has no SyncTeX mapping, so it only
// moves to near the pin's page. The commit a close reference names among rows (the window's rows, in order) - the
// server's ref_commit rule: a 7-40 digit hash in every row, a PR number only in the first `recent` rows
// (REVISION_RECENT; a '#N' deeper is another PR's), first as the subject of its own merge has it ('Merge pull request #N'
// at its start, a squash's '(#N)' at its end), then anywhere in a subject. loose marks the second: a branch name, a
// revert or a later commit may hold the number too. Pure.
function matchRevision(ref: unknown, rows: { id: string; subject?: string }[], recent?: number) {
  const text = String(ref || '');
  for (const match of text.matchAll(/\b[0-9a-f]{7,40}\b/g)) {
    const row = rows.find((candidate) => candidate.id.startsWith(match[0]));
    if (row) return { id: row.id, via: 'sha', tok: match[0], loose: false };
  }
  for (const match of text.matchAll(/#(\d+)/g)) {
    const number = match[1],
      merged = new RegExp('^Merge pull request #' + number + '\\b|\\(#' + number + '\\)$'),
      mentioned = new RegExp('#' + number + '\\b');
    for (const form of [merged, mentioned]) {
      const row = rows.slice(0, recent).find((candidate) => form.test(candidate.subject || ''));
      if (row) return { id: row.id, via: 'pr', tok: '#' + number, loose: form === mentioned };
    }
  }
  return null;
}
// The commit the server finds for the close a person saw (GET /api/revision-diff with the pin alone) and how its
// reference names it: a merge that brought the document a change is left out of the rows (api.md §핀 단위 변경 보기), so
// only the server can tell a short hash or a number for it. A hash of the reference that no such commit has (the last
// commit of the branch, say) leaves its PR number to name one. The server answers for the pin's close of that moment, so
// a commit found through the number counts only when the pin, read after it, still holds the close shown. Null when it
// finds none, cannot be asked, or the pin was closed again meanwhile.
async function referencedCommit(shown: ReviewClose, doc: string | null) {
  const hashes: string[] = shown.ref.match(/\b[0-9a-f]{7,40}\b/g) || [],
    number = /#\d+/.exec(shown.ref)?.[0];
  if (!hashes.length && !number) return null;
  try {
    const { data } = await api('GET /api/revision-diff', {
      query: withDocQuery('?pin=' + shown.id, doc),
      what: '변경 내용 읽기',
      silent: true,
      wait: 5000,
    });
    const commit = data.id,
      hash = hashes.find((candidate) => commit.startsWith(candidate));
    if (hash) return { id: commit, via: 'sha', tok: hash, loose: false };
    if (!number) return null;
    const { pin } = (await api('GET /api/pins/{id}', { id: shown.id, what: '핀 읽기', silent: true, wait: 5000 })).data;
    return sameReviewClose(shown, pin) ? { id: commit, via: 'pr', tok: number, loose: false } : null;
  } catch (error) {
    return null;
  }
}
// A pin's commit: the one its close_ref names (matchRevision over the whole window - a hash not among the loaded rows
// reads further pages until found or the window ends, as the server resolves it; then referencedCommit, for a merge the
// rows leave out - also when the rows only mention the number, or hold it but not the reference's hash), else the most
// recent of the first REVISION_RECENT rows that touched the pin's lines, else the newest.
async function pickRevisionFor(
  target: RevTarget & { readonly shown: ReviewClose },
  seq: number,
  docKey: string | null,
): Promise<{ id: string; via: string; tok?: string; hit?: boolean }> {
  let match = matchRevision(target.ref, REVISION_VIEW.rows, REVISION_RECENT);
  while (
    !match &&
    /\b[0-9a-f]{7,40}\b/.test(String(target.ref || '')) &&
    REVISION_VIEW.more &&
    seq === REVISION_VIEW.seq &&
    docKey === DOC
  ) {
    if (!(await moreRows(docKey, 50))) break;
    match = matchRevision(target.ref, REVISION_VIEW.rows, REVISION_RECENT);
  }
  if (!match || match.loose || (match.via !== 'sha' && /\b[0-9a-f]{7,40}\b/.test(String(target.ref || ''))))
    match = (await referencedCommit(target.shown, docKey)) || match;
  if (match) return match;
  const recent = REVISION_VIEW.rows.slice(0, REVISION_RECENT);
  if (!target.region && target.file) {
    for (const row of recent) {
      if (seq !== REVISION_VIEW.seq || docKey !== DOC) break;
      try {
        const answer = (
          await api('GET /api/revision-diff', {
            query: revisionQuery('?commit=' + encodeURIComponent(row.id), docKey),
            what: '변경 내용 읽기',
            silent: true,
          })
        ).data;
        if (touchesPin(revisionFiles(answer.diff || ''), target)) return { id: row.id, via: 'lines' };
      } catch (error) {}
    }
  }
  return { id: recent[0].id, via: 'latest' };
}
/** Bring a row of the diff to the middle of the view. A changed paragraph comes with its other version, from its top when
 * the two do not fit. */
function bringToChange(row: Element) {
  requestAnimationFrame(() => {
    const pair = row.closest('.review-change-pair'),
      tall = !!pair && pair.getBoundingClientRect().height > window.innerHeight / 2;
    (pair || row).scrollIntoView({ block: tall ? 'start' : 'center' });
  });
}
// A target without lines (a region pin's) marks none and neither hits nor comes near.
function highlightPinLines(target: RevTarget) {
  if (target.past) {
    // A stale line number can fall on unrelated context. Only a pin-specific patch identifies its changed rows.
    drawPinGuide();
    if (REVISION_VIEW.scope?.mode === SCOPE_MODE.PIN) {
      const change = $('#revision-diff').querySelector('.rd-del, .rd-add');
      if (change) bringToChange(change);
    }
    return;
  }
  const { lo: firstLine, hi: lastLine } = target;
  if (firstLine == null || lastLine == null) {
    target.hit = false;
    target.near = false;
    drawPinGuide();
    return;
  }
  if (isPinFileUnshown(target)) {
    drawPinGuide();
    return;
  }
  // Only the pin's own file: in the whole patch the others, each under its header, have the same line numbers.
  const fileIndex = pinFileIndex(REVISION_VIEW.files, target.file),
    whole = $('#revision-file').value === 'all' && !isParagraphDoc(), // a HWP or Word document is one file
    numberOf = (line: Element) =>
      +(line.getAttribute('data-n') ?? findElement(line, '.rd-no', HTMLElement).textContent);
  let file = whole ? -1 : fileIndex;
  const rows = $$('#revision-diff :is(.rd-line:not(.rd-hunk),.pd-line)').filter((line) => {
    if (whole && line.classList.contains('rd-file')) file++;
    return fileIndex >= 0 && file === fileIndex;
  });
  let first: Element | null = null;
  for (const line of rows) {
    if (!(line.classList.contains('rd-add') || line.classList.contains('rd-context'))) continue;
    const lineNumber = numberOf(line);
    if (lineNumber >= firstLine && lineNumber <= lastLine) {
      line.classList.add('rd-pin');
      if (!first) first = line;
    }
  }
  target.hit = !!first || touchesPin(REVISION_VIEW.files, target, 5);
  // when only a neighbouring line changed, the guide never speaks of "the highlighted line": there is none
  target.near = !first && target.hit;
  if (!first) {
    let bestDistance = Infinity;
    for (const line of rows) {
      const lineNumber = numberOf(line);
      if (!lineNumber) continue;
      const distance = Math.min(Math.abs(lineNumber - firstLine), Math.abs(lineNumber - lastLine));
      if (distance < bestDistance) {
        bestDistance = distance;
        first = line;
      }
    }
  }
  drawPinGuide();
  if (first) bringToChange(first);
}
// REVISION_VIEW.back remembers the manuscript document that opened [변경 보기], so [원고로] returns there.
// [원고로] and Esc in the changes view: back to the manuscript view, and to the document it was opened from. The focus
// the closing view had goes to the button on the pin's card that opened it, else to the document (focusHold), not to
// <body>, from which Tab starts the page anew.
function returnToManuscript() {
  const back = takeReturnDocument(),
    pin = REVISION_VIEW.target?.id,
    focused = document.activeElement,
    isLeft = !!focused && $('#revision-view').contains(focused);
  setViewMode(VIEW_MODE.MANUSCRIPT);
  if (back && back !== DOC && docInfo(back)) switchDoc(back);
  if (!isLeft) return;
  const opener = pin ? findAll($('#right'), `[data-id="${pin}"] [data-act="change"]`, HTMLElement) : [];
  focusHold(opener.find((button) => button.getClientRects().length > 0) || $('#left'));
}
/** Go from changed paragraph `number`, which reads `text`, to its place on the pages, whose boxes flash as an arrival's do. The
 * manuscript may have changed since the commit, so the place counts only while that paragraph still reads the same, on
 * the build on screen. Otherwise the view stays and says so. */
async function showParagraphPlace(number: number, text: string) {
  const { seq } = REVISION_VIEW,
    doc = DOC,
    file = documentTreePath() || META?.main || '';
  const { data } = await api('GET /api/snippet', {
    query: withDocQuery(
      '?file=' + encodeURIComponent(file) + '&lo=' + number + '&hi=' + number + '&text=1&levels=1&boxes=1',
      doc,
    ),
    what: '문단 자리 찾기',
    expect: [400],
  });
  if (seq !== REVISION_VIEW.seq || doc !== DOC) return;
  const known = !isRefusal(data) && data.text === text && data.boxes_build === META?.pages_build,
    own = known && data.levels?.find((level) => level.lo === number && level.hi === number),
    boxes = ((own && own.boxes) || []).filter(isPiece);
  if (!boxes.length) {
    lineNote('지금 원고의 쪽에서 이 문단의 자리를 찾지 못했습니다', NOTICE_KIND.INFO);
    return;
  }
  setViewMode(VIEW_MODE.MANUSCRIPT);
  requestAnimationFrame(() => {
    placeAtDepth(boxes[0].page, boxes[0].frac[1], $('#left').clientHeight / 4);
    flashPairBoxes(boxes);
  });
}
/** Open the diff for the selected close, even if another list arrives while switching to the pin's document. */
async function showChange(id: number) {
  const pin = findAnyPin(id);
  if (!pin) return;
  const shown = reviewClose(pin),
    docKey = pdoc(pin),
    back = DOC,
    fromManuscript = !document.body.classList.contains('revision-open');
  if (docKey !== DOC && docInfo(docKey)) {
    const opening = switchDoc(docKey, { retry: () => void showChange(id) }),
      visit = SWITCHSEQ;
    await opening;
    if (DOC !== docKey || visit !== SWITCHSEQ) return;
  }
  openRevisionTarget(fromManuscript, back, {
    id: pin.id,
    file: pin.file || pin.pdf || '',
    name:
      pin.name ||
      String(pin.file || pin.pdf || '')
        .split('/')
        .pop() ||
      '',
    lo: pin.lo,
    hi: pin.hi,
    page: pinPlace(pin).page,
    ref: shown.ref,
    shown,
    region: isRegion(pin),
    past: pastPlace(pin),
  });
  if (LAYOUT === LAYOUT_MODE.NARROW) setSide(false);
  if (document.body.classList.contains('revision-open')) loadRevisions();
  else setViewMode(VIEW_MODE.REVISIONS);
}
// times a comparison asks again, a second apart, for the one before it: past latexdiff's and latexmk's limits together
const REVISION_BUSY_WAITS = 240;
// Asks for the comparison. A document builds one at a time, and opening this view starts the newest commit's: a press
// on another commit while it runs is answered busy, and waits for it here, saying so, instead of stopping on that
// answer. Null: the view moved on while it waited; leaving for the source diff stops the waiting too, and coming back
// asks again (REVISION_VIEW.pdfCommit). The waiting line is cleared only while it still says this wait's words, never
// another comparison's.
async function revisionStart(body: Record<string, unknown>, seq: number, docKey: string | null, id: string) {
  const box = $('#revision-status'),
    waiting = translate('앞선 비교 PDF가 끝나는 대로 이 비교 PDF를 만듭니다. 원고와 핀은 그대로 사용할 수 있습니다.');
  const left = () => {
    if (!revisionCurrent(seq, docKey, id)) return true;
    if (REVISION_VIEW.format === DIFF_FORMAT.PDF) return false;
    setRevisionPdfKey('');
    if (box.textContent === waiting) box.textContent = '';
    return true;
  };
  for (let waits = 0; ; waits++) {
    try {
      return (await api('POST /api/revision-build', { body, what: '비교 PDF 만들기', silent: true })).data;
    } catch (error) {
      const answer = isApiError(error) ? error.data : undefined;
      if (!isRecord(answer) || answer.reason !== 'busy' || waits >= REVISION_BUSY_WAITS) throw error;
      if (left()) return null;
      box.textContent = waiting;
      await new Promise((resolve) => setTimeout(resolve, 1000));
      if (left()) return null;
    }
  }
}
// Starts or reads the comparison PDF of commit id for one visit: a late answer or module import never attaches to
// another view (revisionCurrent after every wait). mountRevisionPdf then owns the zoomable page geometry.
async function loadRevisionPdf(id: string, seq: number, docKey: string | null) {
  const statusBox = $('#revision-status'),
    warningBox = $('#revision-warning'),
    target = REVISION_VIEW.target;
  // for a pin, the comparison is the old side plus only that pin's hunks, unless [커밋 전체 비교] is on or that build
  // already failed
  const pin = target && revisionPinFor(id) && !COMPARISON_SCOPE.whole && !COMPARISON_SCOPE.fallback ? target.id : null,
    base = REVISION_VIEW.base,
    query = pin ? '&pin=' + pin : base ? '&base=' + encodeURIComponent(base) : '';
  try {
    const first = await revisionStart(
      pin ? { commit: id, doc: docKey, pin } : base ? { commit: id, doc: docKey, base } : { commit: id, doc: docKey },
      seq,
      docKey,
      id,
    );
    if (first === null || !revisionCurrent(seq, docKey, id)) return;
    let status = first;
    if (pin && status.scope) {
      COMPARISON_SCOPE.partial = status.scope === SCOPE_MODE.PIN;
      syncRevisionWhole();
    }
    for (let tries = 0; status.state === REVISION_STATE.RUNNING && tries < 180; tries++) {
      if (!revisionCurrent(seq, docKey, id)) return;
      statusBox.textContent = base
        ? '두 커밋 사이의 비교 PDF를 만드는 중입니다. 원고와 핀은 그대로 사용할 수 있습니다.'
        : '선택 커밋의 비교 PDF를 만드는 중입니다. 원고와 핀은 그대로 사용할 수 있습니다.';
      await new Promise((resolve) => setTimeout(resolve, 1000));
      if (!revisionCurrent(seq, docKey, id)) return;
      status = (
        await api('GET /api/revision-build', {
          query: withDocQuery('?commit=' + encodeURIComponent(id) + query, docKey),
          what: '비교 PDF 상태',
          silent: true,
        })
      ).data;
    }
    if (!revisionCurrent(seq, docKey, id)) return;
    if (pin && status.scope === SCOPE_MODE.PIN && status.state === REVISION_STATE.ERROR) {
      // the pin's hunks alone did not compile: show the whole commit, say so in one line
      COMPARISON_SCOPE.fallback = true;
      syncRevisionWhole();
      return loadRevisionPdf(id, seq, docKey);
    }
    if (status.state !== REVISION_STATE.READY)
      throw new Error(
        errText(status) ||
          translate(
            status.state === REVISION_STATE.RUNNING
              ? '비교 PDF 대기 시간이 지났습니다. 다시 열어 재시도하세요.'
              : '비교 PDF를 만들지 못했습니다.',
          ),
      );
    if (status.head && status.head !== id) throw new Error(translate('요청한 커밋과 비교 PDF의 커밋이 다릅니다.'));
    const warnings = Array.isArray(status.warnings) ? status.warnings : [];
    warningBox.hidden = !warnings.length;
    findElement(warningBox, 'summary', HTMLElement).textContent = translateTemplate('빌드 경고 {n}건 보기', {
      n: warnings.length,
    });
    findElement(warningBox, 'pre', HTMLPreElement).textContent = serverLines(warnings.join('\n'));
    warningBox.open = false;
    statusBox.textContent = '비교 PDF를 읽는 중입니다.';
    const response = await fetch(
      at(withDocQuery('/api/revision-pdf?commit=' + encodeURIComponent(id) + query, docKey)),
    );
    if (!response.ok)
      throw new Error(translateTemplate('비교 PDF를 열지 못했습니다 (HTTP {status}).', { status: response.status }));
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (!revisionCurrent(seq, docKey, id)) return;
    const lib = VECTOR_PDF.lib || (await importPdfLibrary());
    if (!revisionCurrent(seq, docKey, id)) return;
    lib.GlobalWorkerOptions.workerSrc = at('/vendor/pdfjs/pdf.worker.min.mjs?v=' + PDFJS_VERSION);
    const loading = lib.getDocument({
      data: bytes,
      isEvalSupported: false,
      useWasm: false,
      enableXfa: false,
      isImageDecoderSupported: HAS_SOUND_DECODER,
    });
    setComparisonLoading(loading);
    const pdf = await loading.promise;
    if (!revisionCurrent(seq, docKey, id)) {
      try {
        void loading.destroy().catch(() => {});
      } catch (error) {}
      return;
    }
    const lead =
      pin && status.scope === SCOPE_MODE.PIN
        ? translateTemplate('핀 #{id}의 변경만', { id: pin }) + ' · '
        : COMPARISON_SCOPE.fallback && target
          ? translate('이 핀의 변경만으로는 비교 PDF를 만들지 못해 커밋 전체를 비교합니다') + ' · '
          : '';
    const sides = { base: String(status.base || '').slice(0, 8), head: id.slice(0, 8), n: pdf.numPages };
    const summary =
      lead +
      (base
        ? translateTemplate('기준 {base} → {head} · {n}쪽 · 읽기 전용 · 빨강 삭제 / 파랑 추가', sides) +
          (status.merge_base
            ? ' · ' + translateTemplate('공통 조상 {mb}부터 비교', { mb: String(status.merge_base).slice(0, 8) })
            : '')
        : translateTemplate('첫 부모 {base} → {head} · {n}쪽 · 읽기 전용 · 빨강 삭제 / 파랑 추가', sides));
    setComparisonDocument(pdf, summary);
    const info = $('#revision-info');
    info.hidden = false;
    info.setAttribute('aria-expanded', String(COMPARISON_SCOPE.fallback));
    info.classList.toggle('has-warnings', warnings.length > 0);
    findElement(info, 'span', HTMLElement).textContent = warnings.length ? String(warnings.length) : '';
    info.dataset.tip = warnings.length
      ? translateTemplate('빌드 경고 {n}건 보기', { n: warnings.length })
      : translate('비교 정보');
    info.setAttribute('aria-label', info.dataset.tip);
    statusBox.textContent = REVISION_VIEW.format === DIFF_FORMAT.PDF ? summary : REVISION_VIEW.rangeLine;
    await mountRevisionPdf(pdf, seq, docKey, id);
  } catch (error) {
    if (revisionCurrent(seq, docKey, id)) {
      clearRevisionPdf();
      setRevisionPdfKey(''); // coming back to [변경 PDF], or pressing it again, asks again
      const data = isApiError(error) ? error.data : undefined;
      statusBox.textContent = translateTemplate('비교 PDF: {error} 소스 diff에서 변경 내용을 확인할 수 있습니다.', {
        error:
          isRecord(data) && data.error
            ? errText(data)
            : error instanceof Error && error.message
              ? error.message
              : translate('표시하지 못했습니다.'),
      });
    }
  }
}

export {
  matchRevision,
  referencedCommit,
  REVISION_RECENT,
  COMPARISON_SCOPE,
  loadRevisions,
  moreRevisions,
  pressRevisionRow,
  renderCommitList,
  chooseRevisionFile,
  returnToManuscript,
  setRevisionFormat,
  setRevisionRange,
  setRevisionSide,
  setRevisionWhole,
  setViewMode,
  showChange,
  showParagraphPlace,
  showRevision,
  toggleRevisionCommits,
  toggleRevisionOther,
};
