// Recover a source object's current PDF boxes without rebinding the saved pin.
import { DOC, META, buildsFromSource } from '../app/state.ts';
import { pdoc, withDocQuery } from '../documents/state.ts';
import { api, API_OUT, isRefusal } from '../platform/api.ts';
import { isPiece, isFrac } from '../pdf/rules-geometry.ts';
import { locateSourceLines } from '../markdown/rules-location.ts';
import { readHistory } from './flow-history.ts';
import { projectSelection, type TrackedRange } from './rules-history.ts';
import { matchStructure, structureBlocks } from './rules-structure.ts';

function sourceObject(pin: Pin) {
  return (
    !!pin.kind?.startsWith('env:') ||
    pin.scope === 'env' ||
    /^\s*(?:\\begin\{|#(?:figure|table|image|math\.equation)\b)/.test(pin.anchor?.head || '')
  );
}

// Resolve only complete objects. A common wrapper (e.g. every figure begins the same
// way) needs an independent Git projection to distinguish it from its neighbours.
function identifySource(pin: Pin, window: SnippetAnswer, track: TrackedRange | null) {
  const lines = window.text?.split('\n');
  if (!lines || lines.length !== window.hi - window.lo + 1) return null;
  const start = window.lo;
  if (track?.evidence && track.lo && track.hi === track.lo) {
    return lines[track.lo - start]?.trim() === track.evidence ? { lo: track.lo, hi: track.lo } : null;
  }
  const found = matchStructure(pin, lines, start, track?.prior, track?.renames);
  if (found) return found;
  if (sourceObject(pin)) {
    if (!track?.lo || !track.hi || track.prior.length) return null;
    const kind = pin.kind?.replace(/^env:/, '').replace(/\*$/, '');
    const blocks = structureBlocks(lines, start).filter(
      (block) =>
        block.lo === track.lo && block.hi === track.hi && (!pin.kind?.startsWith('env:') || kind === block.kind),
    );
    if (blocks.length !== 1) return null;
    const anchor = pin.anchor;
    if (
      !anchor ||
      lines[track.lo - start + anchor.head_off]?.trim() !== anchor.head ||
      lines[track.hi - start - anchor.tail_off]?.trim() !== anchor.tail
    )
      return null;
    return blocks[0];
  }
  if (pin.anchor?.head) {
    const length = (pin.hi || 0) - (pin.lo || 0);
    const local = locateSourceLines({ ...pin, lo: 1, hi: 1 + length, stale: true }, lines);
    if (local) return { lo: local.lo + start - 1, hi: local.hi + start - 1 };
  }
  return track?.lo && track.hi && track.lo >= start && track.hi <= window.hi && track.hi - track.lo <= 8
    ? { lo: track.lo, hi: track.hi }
    : null;
}

async function snippet(file: string, firstLine: number, lastLine: number, boxes = false) {
  const { data, status } = await api('GET /api/snippet', {
    query: withDocQuery(
      '?file=' +
        encodeURIComponent(file) +
        '&lo=' +
        firstLine +
        '&hi=' +
        lastLine +
        '&text=1' +
        (boxes ? '&levels=1&boxes=1' : ''),
    ),
    silent: true,
    within: 3000,
    expect: [400],
  });
  if (status !== 200 || isRefusal(data) || data.lo !== firstLine || data.hi !== lastLine) return null;
  return data;
}

// Read the old object's frame if its immutable build still exists. A pick is a
// read-only computation. Never start a historical build or open the composer.
async function previousFrame(pin: Pin) {
  const info = META?.pages[pin.page - 1];
  if (!info || !pin.pdf_build || pin.pdf_build === META?.pages_build || !isFrac(pin.frac)) return null;
  const [x, y, width, height] = pin.frac;
  const { data } = await api('POST /api/pick', {
    body: {
      page: pin.page,
      doc: DOC || undefined,
      frac: pin.frac,
      pdf_build: pin.pdf_build,
      x0: x * info.pt_w,
      y0: y * info.pt_h,
      x1: (x + width) * info.pt_w,
      y1: (y + height) * info.pt_h,
    },
    silent: true,
    within: 2000,
  });
  if (isRefusal(data) || data.pdf_build !== pin.pdf_build || data.page !== pin.page || data.file !== pin.file)
    return null;
  const level = data.levels?.find((level) => level.lo === pin.lo && level.hi === pin.hi);
  const pieces = level?.boxes?.filter((block) => block.page === pin.page && isPiece(block));
  return pieces?.length === 1 ? pieces[0].frac : null;
}

async function sourcePieces(pin: Pin, pieces: MarkPiece[], current: () => boolean) {
  if (pieces.length !== 1 || !isFrac(pin.frac) || !sourceObject(pin) || !current()) return pieces;
  const frame = pieces[0].frac;
  const old = await previousFrame(pin).catch(() => null);
  // Without the previous build, keep the selected portion only if it still fits
  // inside the current object. Always report this as an estimate.
  const frac = projectSelection(pin.frac, old || frame, frame);
  return frac ? [{ page: pieces[0].page, frac }] : pieces;
}

async function readSourcePlace(pin: Pin, current: () => boolean) {
  const build = META?.pages_build;
  if (
    !build ||
    !META ||
    !buildsFromSource(META.kind) ||
    !pin.file ||
    !pin.lo ||
    !pin.hi ||
    pin.el ||
    API_OUT ||
    pdoc(pin) !== DOC ||
    !current()
  )
    return null;
  const valid = () => current() && build === META?.pages_build;
  const verified = pin.boxes?.filter(isPiece);
  if (verified?.length && !pin.close_ref) return sourcePieces(pin, verified, valid);
  const track = await readHistory(pin, valid).catch(() => null);
  if (!valid() || (track && !track.lo)) return null;
  if (!track && verified?.length) return sourcePieces(pin, verified, valid);
  const file = track && pin.rel_path && track.path !== pin.rel_path ? track.path : pin.file;
  const firstLine = track?.lo || pin.lo,
    lastLine = track?.hi || pin.hi;
  if (lastLine < firstLine || lastLine - firstLine >= 80) return null;
  const start = Math.max(1, firstLine - Math.floor((79 - lastLine + firstLine) / 2));
  let window = await snippet(file, start, start + 79);
  if (!window && valid()) {
    const size = await snippet(file, 1, 1);
    if (!size || !valid()) return null;
    const end = Math.min(start + 79, size.n_lines);
    window = await snippet(file, Math.max(1, end - 79), end);
  }
  if (!window || !valid()) return null;
  const place = identifySource(pin, window, track);
  if (!place || place.lo < window.lo || place.hi > window.hi || place.hi - place.lo >= 80) return null;
  const measured = await snippet(file, place.lo, place.hi, true);
  if (
    !measured ||
    !valid() ||
    measured.boxes_build !== build ||
    measured.file !== window.file ||
    !window.text ||
    measured.text !==
      window.text
        .split('\n')
        .slice(place.lo - window.lo, place.hi - window.lo + 1)
        .join('\n')
  )
    return null;
  const pieces = measured.levels
    ?.find((level) => level.lo === place.lo && level.hi === place.hi)
    ?.boxes?.filter(isPiece);
  if (!pieces?.length) return null;
  return sourcePieces(pin, pieces, valid);
}
export { readSourcePlace, sourceObject };
