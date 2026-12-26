// ------------------------------------------------ The page pictures, asked for in the order they are looked at
// A page's picture is 200 KB to more than 1 MB, and the browser's own lazy loading asks at once for every page within a
// few screens. On a thin line those share it with the page being looked at, the pins and the PDF, and all of them come
// late together. So the pages on screen are asked for from the top, each once the one above it is there, and the pages
// near it one at a time after them - not one that PDF.js has drawn by then: its picture is only looked at behind the canvas (flow-lost-ink.ts), once it is on
// screen. A picture still on its way for a page that is scrolled far away is let go.
import { $, findAll, findMaybe } from '../platform/dom.ts';
import { VECTOR_KEEP_MARGIN } from './state-vector.ts';

// The pages on screen, those near it (also the ones on it), and what watches each; none where the browser cannot tell.
const onScreen = new Set<HTMLElement>(),
  near = new Set<HTMLElement>();
let watching: IntersectionObserver[] = [],
  looking = 0;
// What waits for the first picture on screen (firstPicture).
let waiting: (() => void)[] = [];
/** A page box's own picture. */
function pictureIn(pageBox: HTMLElement) {
  return findMaybe(pageBox, ':scope>img', HTMLImageElement);
}
/** Ask for a page's picture, if it has not been asked for: its address waits in data-picture. */
function askFor(pageBox: HTMLElement) {
  const picture = pictureIn(pageBox),
    address = picture?.dataset.picture;
  if (!picture || !address) return;
  delete picture.dataset.picture;
  picture.loading = 'eager'; // the order is made here
  picture.src = address;
}
/** Let go of a picture that is still on its way: the page is far off now. */
function letGo(pageBox: HTMLElement) {
  const picture = pictureIn(pageBox),
    address = picture?.getAttribute('src');
  if (!picture || !address || picture.complete) return;
  picture.dataset.picture = address;
  picture.removeAttribute('src');
}
/** Whether a page's picture was asked for and has neither come nor failed. */
function isOnItsWay(pageBox: HTMLElement) {
  return pictureIn(pageBox)?.complete === false;
}
const numberOf = (pageBox: HTMLElement) => Number(pageBox.dataset.page);
/** The pages of a set whose picture is still to be asked for, from the first one down. */
function stillToAsk(pages: Set<HTMLElement>) {
  return [...pages].filter((pageBox) => pictureIn(pageBox)?.dataset.picture).sort((a, b) => numberOf(a) - numberOf(b));
}
/** Of the near pages whose picture is still to be asked for, the one read next: below the screen, else above it. */
function nextNear() {
  const left = stillToAsk(near).filter((pageBox) => !pageBox.classList.contains('drawn')),
    top = Math.min(...[...onScreen].map(numberOf));
  return left.find((pageBox) => numberOf(pageBox) > top) || left.at(-1);
}
/** Ask for the picture that is due: the next page on screen, whatever is on its way for a page off it, and else a near
 * page when nothing is on its way. */
function askInTurn() {
  const shown = [...onScreen];
  if (shown.some((pageBox) => !isOnItsWay(pageBox) && !pictureIn(pageBox)?.dataset.picture)) {
    waiting.forEach((go) => go());
    waiting = [];
  }
  if (!shown.length || shown.some(isOnItsWay)) return;
  const next = stillToAsk(onScreen)[0] || ([...near].some(isOnItsWay) ? undefined : nextNear());
  if (next) askFor(next);
}
/** Watch the page boxes just built; those of the document before them are forgotten. */
function watchPictures() {
  watching.forEach((observer) => observer.disconnect());
  onScreen.clear();
  near.clear();
  const pages = findAll($('#doc'), '.pg', HTMLElement);
  if (!window.IntersectionObserver) {
    pages.forEach((pageBox) => {
      askFor(pageBox);
    });
    return;
  }
  const watch = (pagesIn: Set<HTMLElement>, rootMargin: string) =>
    new IntersectionObserver(
      (entries) => {
        for (const { target, isIntersecting } of entries) {
          if (!(target instanceof HTMLElement)) continue;
          if (isIntersecting) pagesIn.add(target);
          else pagesIn.delete(target);
        }
        // once both observers have said what they saw: with one of them behind, a page far off would look due
        clearTimeout(looking);
        looking = setTimeout(() => {
          pages.forEach((pageBox) => {
            if (!near.has(pageBox) && !onScreen.has(pageBox)) letGo(pageBox);
          });
          askInTurn();
        }, 0);
      },
      { root: $('#left'), rootMargin },
    );
  watching = [watch(onScreen, '0px'), watch(near, VECTOR_KEEP_MARGIN)];
  for (const observer of watching) pages.forEach((pageBox) => observer.observe(pageBox));
}
/** Give a page box the address of its picture in another build. On screen the old one stands until the new one is here;
 * elsewhere it goes at once, and the new one is asked for in its turn. */
function renewPicture(pageBox: HTMLElement, address: string) {
  const picture = pictureIn(pageBox);
  if (!picture) return;
  picture.dataset.picture = address;
  if (onScreen.has(pageBox) || !watching.length) askFor(pageBox);
  else picture.removeAttribute('src');
}
// The longest anything waits for it: a connection that died never says that it will not come.
const PICTURE_FIRST_MS = 15_000;
/** Settles once a page on screen has its picture, or will not get one - at once where no page is looked at (a hidden tab, the changes
 * view). */
function firstPicture(): Promise<void> {
  const isLookedAt = !document.hidden && $('#left').getClientRects().length > 0;
  if (!isLookedAt || !watching.length || !findMaybe($('#doc'), '.pg', HTMLElement)) return Promise.resolve();
  return new Promise((resolve) => {
    waiting.push(resolve);
    setTimeout(resolve, PICTURE_FIRST_MS);
  });
}
/** Have the next picture asked for as one of a column arrives or fails. */
function askAsTheyCome(column: HTMLElement) {
  const settled = (event: Event) => {
    if (!(event.target instanceof HTMLImageElement) || !event.target.parentElement?.classList.contains('pg')) return;
    askInTurn();
  };
  column.addEventListener('load', settled, { capture: true });
  column.addEventListener('error', settled, { capture: true });
}
export { askAsTheyCome, firstPicture, renewPicture, watchPictures };
