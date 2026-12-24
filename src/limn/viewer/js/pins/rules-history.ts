import { patchPath } from '../revisions/rules-diff.ts';
// A commit is a starting point for reading, never a new binding for the editor.
function historyBase(pin: Pin, rows: RevisionRow[]) {
  const changes = pin.changes?.filter(
    (change) => change.file === pin.file && change.lo === pin.lo && change.hi === pin.hi,
  );
  if (changes?.length === 1 && pin.close_ref) {
    const hashes = pin.close_ref.match(/\b[0-9a-f]{7,40}\b/g) || [];
    const matches = rows.filter((row) => hashes.some((hash) => row.id.startsWith(hash)));
    if (matches.length) return matches.length === 1 ? matches[0] : null;
  }
  // A build stamp has no UTC offset. Use it only to propose a range for further
  // verification in the current document, and never as proof of an exact match.
  const stamp = /^pages-(\d{14})$/.exec(pin.pdf_build || '')?.[1] || pin.at?.slice(0, 19).replace(/\D/g, '');
  if (stamp?.length !== 14) return null;
  const earlier = rows.filter((row) => row.time?.slice(0, 19).replace(/\D/g, '') <= stamp);
  return earlier[0] || null;
}

interface EditRun {
  oldLine: number;
  newLine: number;
  removed: number;
  added: number;
}
interface TrackedRange {
  lo: number | null;
  hi: number | null;
  prior: string[];
  evidence?: string;
  renames: Map<string, string>;
  path: string;
  root: string;
  added: { start: number; lines: string[] }[];
}

// Git names a file from the top of the repository, a pin from the manuscript folder, which can be a folder of it.
// Answers the folder between the two ('' or 'ms/') when `path` is the pin's file, and null when it is another file.
function manuscriptRoot(pin: Pin, path: string): string | null {
  if (path === pin.rel_path) return '';
  if (path !== pin.file && !pin.file?.endsWith('/' + path)) return null;
  if (!pin.rel_path) return '';
  return path.endsWith('/' + pin.rel_path) ? path.slice(0, -pin.rel_path.length) : null;
}

// Decode exactly one file, its path answered from the manuscript folder as the pin's is.
// Work on changed runs inside hunks: context is unchanged, including lines immediately
// adjacent to an insertion. Git's zero-count starts name the *previous* line. Refuse
// incomplete patches and inconsistent counters.
function trackPatch(pin: Pin, diff: string): TrackedRange | null {
  const firstLine = pin.lo,
    lastLine = pin.hi;
  if (!firstLine || !lastLine || firstLine > lastLine || lastLine - firstLine >= 512 || !diff || diff.length > 524288)
    return null;
  const files = diff.split(/^diff --git /m).slice(1);
  const matches = files.flatMap((file) => {
    const from = patchPath(file, '--- ', 'a/') ?? patchPath(file, 'rename from ');
    const root = from ? manuscriptRoot(pin, from) : null;
    return root === null ? [] : [{ file, root }];
  });
  if (matches.length !== 1) return null;
  const { file, root } = matches[0];
  const to = patchPath(file, '+++ ', 'b/') ?? patchPath(file, 'rename to ');
  if (!to?.startsWith(root)) return null;
  const path = to.slice(root.length);
  if (!path || path.startsWith('/') || path.split('/').some((part) => !part || part.startsWith('.'))) return null;
  const hunks = file.split(/^@@ -/m).slice(1);
  if (!hunks.length) {
    // A pure rename has neither file markers nor hunks. The caller also checks
    // the revision's structured old_path/path pair before using the new path.
    if (!/^similarity index 100%\nrename from [^\n]+\nrename to [^\n]+\n?$/m.test(file) || file.includes('\n--- '))
      return null;
    return { lo: firstLine, hi: lastLine, prior: [], path, root, added: [], renames: new Map() };
  }
  const before = new Map<number, string>();
  const runs: EditRun[] = [];
  const added: TrackedRange['added'] = [];
  let end = 0,
    delta = 0;
  for (const hunk of hunks) {
    const [header, ...lines] = hunk.split('\n');
    const match = /^(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(header);
    if (!match) return null;
    const oldCount = Number(match[2] ?? 1),
      newCount = Number(match[4] ?? 1);
    let oldLine = Number(match[1]) + Number(!oldCount),
      newLine = Number(match[3]) + Number(!newCount);
    if (
      oldLine < 1 ||
      newLine < 1 ||
      oldLine < end ||
      newLine - oldLine !== delta ||
      !Number.isSafeInteger(oldLine + oldCount + newLine + newCount)
    )
      return null;
    end = oldLine + oldCount;
    const newEnd = newLine + newCount,
      block: { start: number; lines: string[] } = { start: newLine, lines: [] };
    let run: EditRun | null = null;
    if (lines.at(-1) === '') lines.pop();
    for (const line of lines) {
      if (line.startsWith('\\ No newline')) continue;
      if (!/^[ +\-]/.test(line)) return null;
      if (line[0] === ' ') run = null;
      else {
        if (!run) {
          run = { oldLine, newLine, removed: 0, added: 0 };
          runs.push(run);
        }
        if (line[0] === '-') run.removed++;
        else run.added++;
      }
      if (line[0] !== '+') {
        if (oldLine >= firstLine && oldLine <= lastLine) before.set(oldLine, line.slice(1));
        oldLine++;
      }
      if (line[0] !== '-') {
        block.lines.push(line.slice(1));
        newLine++;
      }
    }
    if (oldLine !== end || newLine !== newEnd) return null;
    if (block.lines.length) added.push(block);
    delta += newCount - oldCount;
  }
  const prior = before.size === lastLine - firstLine + 1 ? [...before.values()] : [];
  let first = firstLine,
    last = lastLine;
  for (const run of runs) {
    const stop = run.oldLine + run.removed;
    if (stop <= firstLine) first += run.added - run.removed;
    else if (run.oldLine <= firstLine) first = run.newLine;
    if (stop <= lastLine) last += run.added - run.removed;
    else if (run.oldLine <= lastLine) last = run.newLine + run.added - 1;
  }
  return {
    lo: first <= last ? first : null,
    hi: first <= last ? last : null,
    prior,
    path,
    root,
    added,
    renames: new Map(),
  };
}

// Restrict the old drag to its source object before translating between frames.
function projectSelection(drag: number[], from: number[], to: number[]) {
  if (
    ![drag, from, to].every(
      (box) =>
        box.length === 4 &&
        box.every(Number.isFinite) &&
        box[0] >= 0 &&
        box[1] >= 0 &&
        box[2] > 0 &&
        box[3] > 0 &&
        box[0] + box[2] <= 1.001 &&
        box[1] + box[3] <= 1.001,
    )
  )
    return null;
  const out: number[] = [];
  for (const axis of [0, 1]) {
    const left = Math.max(0, (drag[axis] - from[axis]) / from[axis + 2]);
    const right = Math.min(1, (drag[axis] + drag[axis + 2] - from[axis]) / from[axis + 2]);
    if ((right - left) * from[axis + 2] < 0.75 * drag[axis + 2]) return null;
    out[axis] = to[axis] + left * to[axis + 2];
    out[axis + 2] = (right - left) * to[axis + 2];
  }
  return out;
}

// A range diff loses intermediate identities. Follow just one evidenced line,
// not the enclosing replacement hunk. Stop at a deletion without a matching replacement.
function tracePassage(pin: Pin, patches: string[]) {
  if (!pin.lo || pin.lo !== pin.hi || !pin.anchor?.head || patches.length > 6) return null;
  let line = pin.lo;
  let text = pin.anchor.head.trim();
  let path = pin.rel_path;
  let changed = false;
  for (const patch of patches) {
    const step = trackPatch({ ...pin, rel_path: path, lo: line, hi: line }, patch);
    if (!step || (path && path !== step.path)) return null;
    path = step.path;
    if (!step.prior.length) {
      if (!step.lo || step.lo !== step.hi) return null;
      line = step.lo;
      continue;
    }
    if (
      step.prior[0].trim().replace(/\s+/gu, ' ') !== text.replace(/\s+/gu, ' ') ||
      text.length < 16 ||
      text.length > 2048
    )
      return null;
    const found = matchLine(text, step.added);
    if (!found) return null;
    text = found.text;
    line = found.line;
    changed = true;
  }
  return changed ? { lo: line, hi: line, text } : null;
}

// Compare distinctive shingles on both sides of a move. Repeated copies and
// competing near-duplicates supply no evidence about which occurrence survived.
function matchLine(text: string, blocks: TrackedRange['added']) {
  const keys = new Set<string>();
  for (let i = 0; i + 6 <= text.length; i++) keys.add(text.slice(i, i + 6));
  if (keys.size < 10) return null;
  let best = 0,
    runner = 0;
  let match = null;
  for (const block of blocks) {
    for (const [i, raw] of block.lines.entries()) {
      const target = raw.trim();
      if (target.length < text.length * 0.5 || target.length > text.length * 2) continue;
      const seen = new Set<string>();
      for (let j = 0; j + 6 <= target.length; j++) {
        const gram = target.slice(j, j + 6);
        if (keys.has(gram)) seen.add(gram);
      }
      const score = seen.size / keys.size;
      if (score > best) {
        runner = best;
        best = score;
        match = { line: block.start + i, text: target };
      } else runner = Math.max(runner, score);
    }
  }
  return best >= 0.55 && best - runner >= 0.2 ? match : null;
}
export { historyBase, trackPatch, projectSelection, tracePassage };
export type { TrackedRange };
