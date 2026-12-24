/** How far one press or one turn of the wheel zooms. Pure. */

const ZOOM_STEP = 1.2;

// The factor for one wheel tick. One mouse-wheel notch (|deltaY| >= 50 pixels, or a line or page unit) gets the same
// ZOOM_STEP as one button press; a trackpad pinch's finely divided deltaY is composed via exp(-deltaY/100) - the
// inverse of the formula Chrome uses to turn pinch scale into wheel events, so it grows in proportion to how far the
// fingers spread. deltaY is clamped to +-18 so a single event never exceeds one button press's worth (ZOOM_STEP ~
// exp(0.18)).
function wheelFactor(deltaY: number, mode: number) {
  if (!deltaY) return 1;
  if (mode === 1 || mode === 2 || Math.abs(deltaY) >= 50) return deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP;
  return Math.exp(-Math.max(-18, Math.min(18, deltaY)) / 100);
}

export { ZOOM_STEP, wheelFactor };
