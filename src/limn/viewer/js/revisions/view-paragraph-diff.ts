// The changes of a HWP or Word document drawn for a reader (docs/handbook/viewer.md §변경 보기): each changed paragraph as
// it was and as it is now with the changed words marked, the paragraph's number, and the nearest unchanged paragraph on
// each side. These are sentences, so nothing here is a numbered line of code.
import { html, type Html } from '../platform/markup.ts';
import { markHiddenHtml } from '../platform/hidden-chars.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { formatMebibytes } from '../markdown/view-source.ts';
import { changedWords, markedDiffLine } from './view-source-diff.ts';
import { isEmptyParagraph, isUnchanged, readParagraphPatch, regroupedSteps } from './rules-paragraph-diff.ts';
import type { Paragraph, ParagraphPatch, ParagraphStep, Regrouping } from './rules-paragraph-diff.ts';

/** comparison steps one patch may spend on its words: these paragraphs are long and few, unlike a source file's lines */
const WORD_STEPS = 8e6;
/** an unchanged paragraph past this width (a Hangul letter counts two) opens folded to its first lines */
const LONG_NEIGHBOUR = 200;

/** What a drawing leaves out or adds: the unchanged paragraphs around a change, those of the pin the view was opened for
 * among them, and the way from a changed paragraph to its place on the pages. */
interface ParagraphDrawing {
  neighbours: boolean;
  pin?: { lo: number; hi: number } | null;
  reachable?: boolean;
}

/** One side of a change: its label, which names the paragraph's number, and its text. `way` stands at the label's end. */
function changedSide(isNew: boolean, label: string, paragraph: Paragraph, text: Html, way: Html | '' = ''): Html {
  return html`<div class="pd-line ${isNew ? 'review-change-after rd-add' : 'review-change-before rd-del'}" data-n="${paragraph.n}"><div class="pd-head"><strong>${label}</strong>${way}</div>${isEmptyParagraph(paragraph) ? html`<div class="pd-none">${translate('글 없음')}</div>` : html`<div class="pd-text" translate="no">${text}</div>`}</div>`;
}
/** Consecutive paragraphs without text that were added or taken out, as one line. */
function emptyRun(isNew: boolean, run: Paragraph[]): Html {
  const [first, last] = [run[0].n, run[run.length - 1].n];
  return html`<div class="pd-line pd-empty ${isNew ? 'rd-add' : 'rd-del'}" data-n="${first}">${translateTemplate(isNew ? '글 없는 문단 {n}개 추가' : '글 없는 문단 {n}개 삭제', { n: run.length })} · ${translateTemplate('문단 {n}', { n: first === last ? first : first + '–' + last })}</div>`;
}
/** An unchanged paragraph beside a change. A long one shows its first lines until it is opened. */
function neighbour(paragraph: Paragraph): Html {
  const text = html`<span class="pd-at">${translateTemplate('문단 {n}', { n: paragraph.n })}</span> <span translate="no">${markHiddenHtml(paragraph.text)}</span>`,
    width = paragraph.text.length + (paragraph.text.match(/[^\0-\u0fff]/g) || []).length;
  return width > LONG_NEIGHBOUR
    ? html`<details class="pd-line pd-same rd-context" data-n="${paragraph.n}"><summary><span class="pd-fold">${text}</span></summary></details>`
    : html`<div class="pd-line pd-same rd-context" data-n="${paragraph.n}">${text}</div>`;
}
/** The unchanged steps of a place worth showing: the nearest one with text on each side of every change, and the pin's
 * own paragraphs. */
function shownNeighbours(steps: ParagraphStep[], pin: ParagraphDrawing['pin']): Set<ParagraphStep> {
  const shown = new Set<ParagraphStep>();
  for (const order of [steps, [...steps].reverse()]) {
    let seeking = false;
    for (const step of order)
      if (!isUnchanged(step)) seeking = true;
      else if (step.now && !isEmptyParagraph(step.now)) {
        if (seeking || (pin && step.now.n >= pin.lo && step.now.n <= pin.hi)) shown.add(step);
        seeking = false;
      }
  }
  return shown;
}
/** The label of one version's paragraph, by its number there. */
function versionLabel(isNew: boolean, paragraph: Paragraph): string {
  return translate(isNew ? '이후 버전' : '이전 버전') + ' · ' + translateTemplate('문단 {n}', { n: paragraph.n });
}
/** The way from a paragraph of the version on the pages to its place there; '' when there is none. */
function wayToPlace(paragraph: Paragraph, drawing: ParagraphDrawing): Html | '' {
  return drawing.reachable && !isEmptyParagraph(paragraph)
    ? html`<button class="btn-ghost btn-sm" data-act="paragraph-place" data-n="${paragraph.n}" data-tip="${translate('지금 원고에서 이 문단이 있는 자리로 갑니다')}">${translate('원고에서 보기')}</button>`
    : '';
}
/** A paragraph that was split, or paragraphs that were joined: everything it was, then everything it is now, their words
 * compared as one text. */
function drawRegrouping({ was, now }: Regrouping, drawing: ParagraphDrawing, budget: { left: number }): Html {
  const marks = changedWords(
      ['@@ ', ...was.map(({ text }) => '-' + text), ...now.map(({ text }) => '+' + text)],
      budget,
    ),
    side = (isNew: boolean, paragraphs: Paragraph[], first: number) =>
      html`<div class="pd-side">${paragraphs.map((paragraph, index) =>
        isEmptyParagraph(paragraph)
          ? emptyRun(isNew, [paragraph])
          : changedSide(
              isNew,
              versionLabel(isNew, paragraph),
              paragraph,
              markedDiffLine(paragraph.text, marks.get(first + index)),
              isNew ? wayToPlace(paragraph, drawing) : '',
            ),
      )}</div>`;
  return html`<div class="review-change-pair">${side(false, was, 1)}${side(true, now, 1 + was.length)}</div>`;
}
/** One place that changed, in reading order. */
function drawPlace(steps: ParagraphStep[], drawing: ParagraphDrawing, budget: { left: number }): Html {
  const parts: Html[] = [],
    shown = drawing.neighbours ? shownNeighbours(steps, drawing.pin) : new Set<ParagraphStep>(),
    regroupings = new Map(regroupedSteps(steps).map((regrouping) => [regrouping.from, regrouping]));
  for (let at = 0; at < steps.length; at++) {
    const regrouping = regroupings.get(at);
    if (regrouping) {
      parts.push(drawRegrouping(regrouping, drawing, budget));
      at = regrouping.to;
      continue;
    }
    const { was, now } = steps[at];
    if (isUnchanged(steps[at])) {
      if (now && shown.has(steps[at])) parts.push(neighbour(now));
      continue;
    }
    const way = now ? wayToPlace(now, drawing) : '';
    if (was && now) {
      const marks = changedWords(['@@ ', '-' + was.text, '+' + now.text], budget);
      parts.push(
        html`<div class="review-change-pair">${changedSide(false, versionLabel(false, was), was, markedDiffLine(was.text, marks.get(1)))}${changedSide(true, versionLabel(true, now), now, markedDiffLine(now.text, marks.get(2)), way)}</div>`,
      );
      continue;
    }
    const isNew = !!now,
      one = now || was;
    if (!one) continue;
    if (!isEmptyParagraph(one)) {
      parts.push(
        html`<div class="review-change-pair">${changedSide(isNew, translateTemplate(isNew ? '추가한 문단 {n}' : '지운 문단 {n}', { n: one.n }), one, markHiddenHtml(one.text), way)}</div>`,
      );
      continue;
    }
    const run = [one];
    for (; at + 1 < steps.length; at++) {
      const next = steps[at + 1],
        more = isNew ? next.now : next.was;
      if (!more || (isNew ? next.was : next.now) || !isEmptyParagraph(more)) break;
      run.push(more);
    }
    parts.push(emptyRun(isNew, run));
  }
  return html`<div class="pd-place">${parts}</div>`;
}
/** What git says of the file itself, in sentences. */
function fileSentences(patch: ParagraphPatch): string[] {
  return [
    patch.made ? translate('이 변경에서 새로 생긴 문서입니다.') : '',
    patch.removed ? translate('이 변경에서 지워진 문서입니다.') : '',
    patch.renamed ? translateTemplate('파일 이름이 {from}에서 {to}(으)로 바뀌었습니다.', patch.renamed) : '',
    patch.mode ? translateTemplate('파일 권한이 {from}에서 {to}(으)로 바뀌었습니다.', patch.mode) : '',
  ].filter(Boolean);
}
/** A HWP or Word document's patch as its changed paragraphs, after the sentences said about the document and the patch.
 * A character that would hide or reorder the text is in its box (markHiddenHtml). */
function renderParagraphDiff(patch: string, drawing: ParagraphDrawing): Html {
  const read = readParagraphPatch(patch),
    budget = { left: WORD_STEPS },
    say = (sentence: string) => html`<div class="pd-note">${sentence}</div>`;
  return html`${fileSentences(read).map(say)}${read.places.map((steps) => drawPlace(steps, drawing, budget))}${read.notes.map(say)}`;
}

/** Why the paragraphs of one version of a document could not be read (GET /api/revision-diff `unread`), as the end of a
 * sentence. */
function unreadReason(side: UnreadSide): string {
  switch (side.reason) {
    case 'document_password':
      return translate('암호가 걸린 문서입니다.');
    case 'document_password_or_old':
      return translate('암호가 걸렸거나 옛 형식인 문서입니다.');
    case 'document_distribution':
      return translate('배포용 문서라 글이 잠겨 있습니다.');
    case 'document_damaged':
      return translate('파일이 손상됐거나 이 형식의 문서가 아닙니다.');
    case 'source_too_large':
      return side.bytes && side.limit
        ? translateTemplate('파일이 {size}로 한도 {limit}를 넘습니다.', {
            size: formatMebibytes(side.bytes),
            limit: formatMebibytes(side.limit),
          })
        : translate('문서가 커서 읽기 한도를 넘습니다.');
    case 'not_a_file':
      return translate('이 경로가 파일이 아닙니다.');
    default:
      return translate('Git에서 파일을 꺼내지 못했습니다.');
  }
}
/** The one sentence said in place of a comparison: only the formatting changed, or which version could not be read and
 * why. '' when the answer has words to compare. */
function withoutWords(answer: RevisionDiff): string {
  if (answer.format_only) return translate('글은 그대로이고 서식·그림·표 모양처럼 글이 아닌 것만 바뀌었습니다.');
  const { old: before, new: after } = answer.unread || {};
  if (before && after && before.reason === after.reason)
    return translateTemplate('두 버전을 모두 읽지 못해 비교할 수 없습니다: {why}', { why: unreadReason(after) });
  return [
    before ? translateTemplate('이전 버전을 읽지 못해 비교할 수 없습니다: {why}', { why: unreadReason(before) }) : '',
    after ? translateTemplate('이후 버전을 읽지 못해 비교할 수 없습니다: {why}', { why: unreadReason(after) }) : '',
  ]
    .filter(Boolean)
    .join('\n');
}
export { renderParagraphDiff, withoutWords };
