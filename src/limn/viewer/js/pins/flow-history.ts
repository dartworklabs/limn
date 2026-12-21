// Only an explicit jump reads history. No source position here can reach the pin editor.
import { DOC, META } from '../app/state.ts';
import { pdoc, pinHasComparison, withDocQuery } from '../documents/state.ts';
import { api, API_OUT } from '../platform/api.ts';
import { historyBase, trackPatch, type TrackedRange } from './rules-history.ts';
import { matchStructure } from './rules-structure.ts';

function movedBlock(pin: Pin, track: TrackedRange) {
  if (!track.prior.length) return null;
  const hits = track.added.flatMap(
    ({ start, lines }) => matchStructure(pin, lines, start, track.prior, track.renames) ?? [],
  );
  return hits.length === 1 ? hits[0] : null;
}

// A range of commits is read as one patch. It may change the line count before a
// pin without ever touching the selection (and therefore has no pin-scoped hunks).
async function readHistory(pin: Pin, current: () => boolean) {
  const doc = pdoc(pin);
  if (API_OUT || !pin.file || !pin.lo || !pin.hi || !pinHasComparison(pin) || doc !== DOC || !current()) return null;
  const { data } = await api('GET /api/revisions', { query: withDocQuery('?limit=50', doc), silent: true, wait: 2500 });
  if (!current()) return null;
  const rows = data.revisions || [];
  const head = rows[0],
    base = historyBase(pin, rows);
  if (!head || !base || !current()) return null;
  // The close commit can carry a label or filename even when no later change touches the figure.
  const range = base.id !== head.id;
  const { data: patch } = await api('GET /api/revision-diff', {
    query: withDocQuery(
      '?commit=' + encodeURIComponent(head.id) + (range ? '&base=' + encodeURIComponent(base.id) : ''),
      doc,
    ),
    silent: true,
    wait: 3000,
  });
  if (
    !current() ||
    patch.truncated !== false ||
    patch.id !== head.id ||
    (range ? patch.base !== base.id : !!patch.base) ||
    (patch.merge_base && patch.merge_base !== base.id)
  )
    return null;
  const track = trackPatch(pin, patch.diff);
  if (!track) return null;
  if (!range) {
    // The pin's recorded change already uses the new side of the close commit.
    // Never apply that commit's line delta twice.
    track.lo = pin.lo;
    track.hi = pin.hi;
  }
  const folder = track.path.slice(0, track.path.lastIndexOf('/') + 1);
  for (const file of patch.files || []) {
    if (!file.old_path) continue;
    track.renames.set(file.old_path, file.path);
    if (folder && file.old_path.startsWith(folder) && file.path.startsWith(folder))
      track.renames.set(file.old_path.slice(folder.length), file.path.slice(folder.length));
  }
  // The range diff can consist entirely of earlier insertions. The close itself
  // can still identify the block by its label, even if two wrappers are identical.
  if (
    range &&
    !track.prior.length &&
    pin.kind?.startsWith('env:') &&
    pin.close_ref?.includes(base.id.slice(0, 7)) &&
    current()
  ) {
    try {
      const { data: close } = await api('GET /api/revision-diff', {
        query: withDocQuery('?commit=' + encodeURIComponent(base.id), doc),
        silent: true,
        wait: 1800,
      });
      if (!current()) return null;
      if (close.id === base.id && !close.base && close.truncated === false) {
        const change = trackPatch(pin, close.diff);
        const first = pin.lo,
          last = pin.hi;
        const source = change?.added.find((block) => block.start <= first && block.start + block.lines.length > last);
        if (source) track.prior = source.lines.slice(first - source.start, last - source.start + 1);
      }
    } catch {
      if (!current()) return null;
    }
  }
  const moved = movedBlock(pin, track);
  if (moved) {
    track.lo = moved.lo;
    track.hi = moved.hi;
  }
  if (
    track.path !== pin.rel_path &&
    pin.rel_path &&
    !patch.files?.some((file) => file.old_path === pin.rel_path && file.path === track.path)
  )
    return null;
  return track;
}

async function historyLines(pin: Pin) {
  const doc = DOC,
    stamp = META?.src_mtime;
  const track = await readHistory(pin, () => DOC === doc && META?.src_mtime === stamp);
  return track?.lo && track.hi && track.hi - track.lo < 80 ? { lo: track.lo, hi: track.hi } : null;
}
export { readHistory, historyLines };
