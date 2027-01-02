/** How fast a dragged panel or sheet was moving when the finger let it go (docs/handbook/viewer.md §패널 폭과 시트 높이).
 * Times are the input's own (event.timeStamp), not when the page came round to hearing of it: a busy page hears several
 * moves at once or each one late, and judged by that a slow drag closed the panel and a flick did nothing. */

/** Where a dragging finger was, along the drag, and when. */
type DragSample = [time: number, position: number];

/** The stretch before a release that its speed is the mean of. */
const RELEASE_WINDOW_MS = 100;

/** Adds a sample to a drag, the press being its first, and drops those no later release can ask for: a release needs
 * where the finger was a window earlier, which is the newest sample at least that old. */
function dragSample(samples: DragSample[], time: number, position: number): void {
  samples.push([time, position]);
  while (samples.length > 2 && time - samples[1][0] >= RELEASE_WINDOW_MS) samples.shift();
}

/** The mean speed over the window before a release at time released, in px/ms, positive toward larger positions. A finger
 * that rests sends no moves, so it stood at each sample until the next: one that stopped a window before it lifted has
 * no speed, however fast it came there. A drag shorter than the window is measured from its press. */
function dragSpeed(samples: DragSample[], released: number): number {
  if (!samples.length) return 0;
  const since = released - RELEASE_WINDOW_MS,
    from = samples.filter(([time]) => time <= since).pop() || samples[0],
    last = samples[samples.length - 1];
  return (last[1] - from[1]) / Math.max(1, released - Math.max(from[0], since));
}

export { dragSample, dragSpeed };
export type { DragSample };
