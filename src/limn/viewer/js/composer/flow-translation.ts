/** Show an on-device Korean translation in both views of a PDF selection. The note and saved quote are independent. */
import { COMPOSE, META, captureVisit, currentVisit, type Visit } from '../app/state.ts';
import { releasedDrag } from '../pdf/input-selection.ts';
import { dragChoice, dragPage, initialChoice } from '../pdf/view-quote.ts';
import type { Passage } from '../pdf/view-passage.ts';
import { $, findAll } from '../platform/dom.ts';
import { translate } from '../platform/i18n.ts';
import { placeSelectionPopover } from './view-selection-popover.ts';
import type { PickDrag } from './state-seams.ts';

const translationLanguages = { sourceLanguage: 'en', targetLanguage: 'ko' };
const translationButtons = findAll(document, '[data-act=translate-selection]', HTMLButtonElement);
const translationOutputs = [$('#sp-translation'), $('#c-translation')];

/** An in-memory Undo can restore the same selection and drag, but only in their original document visit. */
interface LatePassage {
  readonly visit: Visit;
  readonly drag: NonNullable<ReturnType<typeof releasedDrag>>;
  readonly text: Passage;
}
const latePassages = new WeakMap<ComposerSelection, LatePassage>();

/** A drag on the PNG can precede even the PDF.js import. Keep the request only as long as
 * the released drag survives, including while its draft can be restored by Undo. */
interface WaitingPassage {
  readonly visit: Visit;
  readonly selection: ComposerSelection;
  readonly region: PickDrag;
  readonly downhill: boolean;
}
const waitingPassages = new WeakMap<LatePassage['drag'], WaitingPassage>();

/** The note can open before PDF.js finishes reading the drag. Recover only its text for
 * translation, without revising the chosen mode, pin quote or saved draft. */
async function recoverSelectionTranslation(region: PickDrag, downhill: boolean) {
  const selection = COMPOSE.current;
  const drag = releasedDrag(COMPOSE.box);
  if (!drag || drag.choice || !selection || selection.el || dragChoice(selection)) return;
  if (!selection.pdf_build || selection.pdf_build !== META?.pages_build) return;
  if (selection.pdf_build !== region.pdf_build || selection.page !== region.page) return;
  const visit = captureVisit();
  const read = dragPage(region.page);
  if (!read) {
    waitingPassages.set(drag, { visit, selection, region, downhill });
    return;
  }
  waitingPassages.delete(drag);
  const page = await read.ready;
  if (!page || !currentVisit(visit) || selection.pdf_build !== META?.pages_build || dragPage(region.page) !== read)
    return;
  const { text } = initialChoice(page, region.frac, downhill);
  if (!text) return;
  // A badge move advances the pick sequence without replacing the draft. Undo can also restore it after this read.
  latePassages.set(selection, { visit, drag, text });
  if (selectedPassage() === text) await syncSelectionTranslation();
}

/** Prefer the chosen mode, including an explicit area. A late passage is available only
 * for a drag that had no choice when the note opened. */
function selectedPassage() {
  const selection = COMPOSE.current;
  if (!selection?.pdf_build || selection.pdf_build !== META?.pages_build) return null;
  const drag = releasedDrag(COMPOSE.box);
  const choice = selection.offline ? drag?.choice : dragChoice(selection);
  if (choice) return choice.mode !== 'area' ? choice[choice.mode] : null;
  const late = latePassages.get(selection);
  return late && late.drag === drag && currentVisit(late.visit) ? late.text : null;
}

let offeredPassage: ReturnType<typeof selectedPassage> = null;
let openTranslation: AbortController | null = null;

/** Keep the two disclosures in step across a handoff to Details. Only the result is always in Korean. */
function drawTranslation(text: string, language = document.documentElement.lang) {
  for (const button of translationButtons) {
    button.setAttribute('aria-expanded', String(!!text));
    button.textContent = text ? translate('번역 닫기') : translate('한국어로 번역');
  }
  for (const output of translationOutputs) {
    output.hidden = !text;
    output.lang = language;
    output.textContent = text;
  }
  placeSelectionPopover();
}

/** Closing during model setup or translation also invalidates callbacks that race the abort. */
function closeTranslation() {
  openTranslation?.abort();
  openTranslation = null;
  drawTranslation('');
}

/** Resume a PNG drag on PDF open or Undo. Check support without creating a translator.
 * Unsupported or blocked language pairs leave the controls hidden. */
async function syncSelectionTranslation() {
  const drag = releasedDrag(COMPOSE.box);
  const waiting = drag && waitingPassages.get(drag);
  if (waiting && waiting.selection === COMPOSE.current && currentVisit(waiting.visit))
    void recoverSelectionTranslation(waiting.region, waiting.downhill);
  const passage = selectedPassage();
  if (offeredPassage === passage) return;
  offeredPassage = passage;
  for (const button of translationButtons) button.hidden = true;
  closeTranslation();
  const translator = window.Translator;
  if (
    !passage?.quote.trim() ||
    typeof translator?.create !== 'function' ||
    typeof translator.availability !== 'function'
  )
    return;
  const visit = captureVisit();
  try {
    const availability = await translator.availability(translationLanguages);
    if (!currentVisit(visit) || passage !== selectedPassage()) return;
    if (availability !== 'available' && availability !== 'downloadable' && availability !== 'downloading') return;
    for (const button of translationButtons) button.hidden = false;
    placeSelectionPopover();
  } catch {
    // The browser can deny availability checks even when it exposes Translator.
  }
}

/** Create in the click handler while user activation is live. Only this request may update its original passage. */
async function toggleSelectionTranslation() {
  if (openTranslation) {
    closeTranslation();
    return;
  }
  const passage = selectedPassage();
  const translator = window.Translator;
  if (!passage || passage !== offeredPassage || !translator || translationButtons.every((button) => button.hidden))
    return;
  const visit = captureVisit();
  openTranslation = new AbortController();
  const { signal } = openTranslation;
  const current = () => !signal.aborted && currentVisit(visit) && selectedPassage() === passage;
  drawTranslation(translate('번역기 준비 중…'));
  let session: PassageTranslator | undefined;
  try {
    session = await translator.create({
      ...translationLanguages,
      signal,
      monitor: (monitor) => {
        monitor.addEventListener(
          'downloadprogress',
          () => {
            if (!session && current()) drawTranslation(translate('언어 팩 다운로드 중…'));
          },
          { once: true, signal },
        );
      },
    });
    if (!current()) return;
    drawTranslation(translate('번역 중…'));
    const result = await session.translate(passage.quote, { signal });
    if (!current()) return;
    if (result.trim()) drawTranslation(result, 'ko');
    else drawTranslation(translate('선택한 글을 번역하지 못했습니다.'));
  } catch (error) {
    if (!current()) return;
    if (!session) drawTranslation(translate('번역기를 준비하지 못했습니다.'));
    else if (error instanceof Error && error.name === 'QuotaExceededError')
      drawTranslation(translate('더 짧게 선택해 주세요.'));
    else drawTranslation(translate('선택한 글을 번역하지 못했습니다.'));
  } finally {
    session?.destroy();
  }
}

export { recoverSelectionTranslation, syncSelectionTranslation, toggleSelectionTranslation };
