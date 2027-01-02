// Only an explicit jump reads history. No source position here can reach the pin editor.
import { DOC, META } from '../app/state.ts';
import { pdoc, pinHasComparison, withDocQuery } from '../documents/state.ts';
import { api, API_OUT } from '../platform/api.ts';
import { historyBase, trackPatch, tracePassage, type TrackedRange } from './rules-history.ts';
import { matchStructure } from './rules-structure.ts';

function movedBlock(pin: Pin, track: TrackedRange) {
  if (!track.prior.length) return null;
  const hits = track.added.flatMap(
    ({ start, lines }) => matchStructure(pin, lines, start, track.prior, track.renames) ?? [],
  );
  return hits.length === 1 ? hits[0] : null;
}

// Only a failed net projection warrants additional reads. A history page may
// omit merge parents or intervening commits. Require a real, contiguous path.
async function followRewrites(pin: Pin, rows: RevisionRow[], base: RevisionRow, current: () => boolean) {
  const stop = rows.indexOf(base);
  if (stop < 2 || stop > 6 || !pin.rel_path || pin.lo !== pin.hi || !pin.anchor?.head || pin.kind?.startsWith('env:'))
    return null;
  const steps = rows.slice(0, stop);
  if (!steps.every((row, index) => row.parents?.length === 1 && row.parents[0] === rows[index + 1].id)) return null;
  const patches: string[] = [];
  const deadline = performance.now() + 1500;
  for (const step of steps.reverse()) {
    const remaining = Math.floor(deadline - performance.now());
    if (!current() || remaining < 100) return null;
    const { data } = await api('GET /api/revision-diff', {
      query: withDocQuery('?commit=' + encodeURIComponent(step.id), pdoc(pin)),
      silent: true,
      within: remaining,
    });
    if (!current() || data.truncated !== false || data.id !== step.id || data.base || data.diff.length > 524288)
      return null;
    patches.push(data.diff);
  }
  return tracePassage(pin, patches);
}

// A range of commits is read as one patch. It may change the line count before a
// pin without ever touching the selection (and therefore has no pin-scoped hunks).
async function readHistory(pin: Pin, current: () => boolean) {
  const doc = pdoc(pin);
  if (API_OUT || !pin.file || !pin.lo || !pin.hi || !pinHasComparison(pin) || doc !== DOC || !current()) return null;
  const { data } = await api('GET /api/revisions', {
    query: withDocQuery('?limit=50', doc),
    silent: true,
    within: 2500,
  });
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
    within: 3000,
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
    if (!file.old_path?.startsWith(track.root) || !file.path.startsWith(track.root)) continue;
    const from = file.old_path.slice(track.root.length),
      to = file.path.slice(track.root.length);
    track.renames.set(from, to);
    if (folder && from.startsWith(folder) && to.startsWith(folder))
      track.renames.set(from.slice(folder.length), to.slice(folder.length));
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
        within: 1800,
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
    !patch.files?.some((file) => file.old_path === track.root + pin.rel_path && file.path === track.root + track.path)
  )
    return null;
  if (
    range &&
    !moved &&
    pin.lo === pin.hi &&
    track.prior.length === 1 &&
    track.prior[0].trim().replace(/\s+/gu, ' ') === pin.anchor?.head?.trim().replace(/\s+/gu, ' ') &&
    (pin.kind === 'paragraph' || pin.kind === 'lines' || pin.kind === 'md:paragraph')
  ) {
    const direct = tracePassage(pin, [patch.diff]);
    const traced = direct ?? (await followRewrites(pin, rows, base, current).catch(() => null));
    // The hunk's first line is not evidence when a rewrite could not be traced.
    if (!current() || !traced) return null;
    track.lo = traced.lo;
    track.hi = traced.hi;
    track.evidence = traced.text;
  }
  return track;
}

async function historyLines(pin: Pin) {
  const doc = DOC,
    stamp = META?.src_mtime;
  const track = await readHistory(pin, () => DOC === doc && META?.src_mtime === stamp);
  return track?.lo && track.hi && track.hi - track.lo < 80
    ? { lo: track.lo, hi: track.hi, evidence: track.evidence }
    : null;
}
export { readHistory, historyLines };
