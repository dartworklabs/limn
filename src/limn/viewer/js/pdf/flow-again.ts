// ------------------------------------------------ Asking again for what the network did not bring
// A phone loses its connection for a moment and a server restarts. A browser never asks again for a picture that failed,
// and a page with neither its picture nor its PDF is white.
const FIRST_WAIT_MS = 2000,
  LONGEST_WAIT_MS = 30000;
/** A repeated attempt at one thing: later() has work run after a wait that doubles from one attempt to the next, or as
 * soon as the browser says that it is online; came() has the next wait start short again. */
function askAgain(work: () => void) {
  let timer = 0,
    wait = FIRST_WAIT_MS;
  const run = () => {
    clearTimeout(timer);
    timer = 0;
    work();
  };
  window.addEventListener('online', () => {
    if (timer) run();
  });
  return {
    later() {
      if (timer) return;
      timer = setTimeout(run, wait);
      wait = Math.min(wait * 2, LONGEST_WAIT_MS);
    },
    came() {
      wait = FIRST_WAIT_MS;
    },
  };
}
// The page pictures that did not arrive; one leaves the set as it is asked for again.
const missing = new Set<HTMLImageElement>();
const pictures = askAgain(() => {
  // not one that has another build's address by now: that one is on its way, or waits for its turn (flow-pictures.ts)
  const asked = [...missing].filter(
    (picture) => picture.isConnected && picture.hasAttribute('src') && picture.complete && !picture.naturalWidth,
  );
  missing.clear();
  for (const picture of asked) picture.src = picture.src;
});
/** Has the pictures of the pages in a column asked for again until they arrive. */
function keepPicturesComing(column: HTMLElement) {
  const pagePicture = (event: Event) =>
    event.target instanceof HTMLImageElement && event.target.parentElement?.classList.contains('pg')
      ? event.target
      : null;
  column.addEventListener(
    'error',
    (event) => {
      const picture = pagePicture(event);
      if (!picture) return;
      missing.add(picture);
      pictures.later();
    },
    { capture: true },
  );
  column.addEventListener(
    'load',
    (event) => {
      if (pagePicture(event)) pictures.came();
    },
    { capture: true },
  );
}
export { askAgain, keepPicturesComing };
