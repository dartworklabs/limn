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
  renames: Map<string, string>;
  path: string;
  added: { start: number; lines: string[] }[];
}

function sourcePath(pin: Pin, path: string) {
  return pin.rel_path ? path === pin.rel_path : path === pin.file || pin.file?.endsWith('/' + path);
}

// Decode exactly one file. Work on changed runs inside hunks: context is unchanged,
// including lines immediately adjacent to an insertion. Git's zero-count starts
// name the *previous* line. Refuse incomplete patches and inconsistent counters.
function trackPatch(pin: Pin, diff: string): TrackedRange | null {
  const firstLine = pin.lo,
    lastLine = pin.hi;
  if (!firstLine || !lastLine || firstLine > lastLine || lastLine - firstLine >= 512 || !diff || diff.length > 524288)
    return null;
  const files = diff.split(/^diff --git /m).slice(1);
  const matches = files.filter((file) => {
    const from = /^--- a\/([^\n\t]+)/m.exec(file)?.[1] ?? /^rename from ([^\n]+)/m.exec(file)?.[1];
    return from && sourcePath(pin, from);
  });
  if (matches.length !== 1) return null;
  const file = matches[0];
  const path = /^\+\+\+ b\/([^\n\t]+)/m.exec(file)?.[1] ?? /^rename to ([^\n]+)/m.exec(file)?.[1];
  if (!path || path.startsWith('/') || path.split('/').some((part) => !part || part.startsWith('.'))) return null;
  const hunks = file.split(/^@@ -/m).slice(1);
  if (!hunks.length) {
    // A pure rename has neither file markers nor hunks. The caller also checks
    // the revision's structured old_path/path pair before using the new path.
    if (!/^similarity index 100%\nrename from [^\n]+\nrename to [^\n]+\n?$/m.test(file) || file.includes('\n--- '))
      return null;
    return { lo: firstLine, hi: lastLine, prior: [], path, added: [], renames: new Map() };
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
  return { lo: first <= last ? first : null, hi: first <= last ? last : null, prior, path, added, renames: new Map() };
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

export { historyBase, trackPatch, projectSelection };
export type { TrackedRange };
