import { patchPath } from '../revisions/rules-diff.ts';
// A candidate names one recorded edit. Only a verified, complete replacement gets a group checkbox.
type ReviewEdit = { before: string; after: string; separate: boolean };

/** A new close, another file, even one extra range or a different document requires a fresh comparison. */
function reviewCandidateKey(pin: Pin, doc: string | null): string | null {
  const change = pin.changes?.[0];
  if (
    !change ||
    pin.changes?.length !== 1 ||
    !pin.done_at ||
    pin.changes_at !== pin.done_at ||
    !change.file ||
    !Number.isSafeInteger(change.lo) ||
    !Number.isSafeInteger(change.hi) ||
    change.lo < 1 ||
    change.hi < change.lo ||
    typeof pin.close_ref !== 'string' ||
    !pin.close_ref.trim()
  )
    return null;
  return JSON.stringify([doc, pin.close_ref, change.file, change.lo, change.hi]);
}

/** Read only the one recorded block the server attributed to this pin. A whole-commit answer is usable
 * only if this one block accounts for the entire commit. The new-side line numbers must agree exactly. */
function recordedReviewEdit(answer: RevisionDiff, commit: string, pin: Pin): ReviewEdit | null {
  const scope = answer.scope,
    change = pin.changes?.[0];
  if (
    !change ||
    answer.id !== commit ||
    !scope ||
    scope.pin !== pin.id ||
    scope.source !== 'changes' ||
    scope.hunks !== 1 ||
    (scope.mode !== 'pin' && !(scope.mode === 'commit' && scope.other === 0))
  )
    return null;
  const patch = scope.mode === 'pin' ? scope : answer;
  if (patch.truncated || !patch.diff) return null;
  const lines = patch.diff.split('\n');
  const index = lines.findIndex((line) => line.startsWith('@@ '));
  const header = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(lines[index] || '');
  const path = patchPath(lines[index - 1] || '', '+++ ', 'b/');
  if (!header || !path || !(change.file === path || change.file.endsWith('/' + path))) return null;
  let start = Number(header[1]);
  let trailing = false;
  const before: string[] = [],
    after: string[] = [];
  for (const line of lines.slice(index + 1)) {
    if (line.startsWith(' ')) {
      if (!before.length && !after.length) start++;
      else trailing = true;
    } else if (trailing && line) return null;
    else if (line.startsWith('-')) before.push(line.slice(1));
    else if (line.startsWith('+')) after.push(line.slice(1));
    else if (line) return null;
  }
  if (!before.length || !after.length || start !== change.lo || start + after.length - 1 !== change.hi) return null;
  const oldText = before.join('\n'),
    newText = after.join('\n');
  if (!oldText.trim() || !newText.trim() || oldText === newText) return null;
  // Flag numeric and polarity language conservatively. Never infer that a replacement is correct.
  const sensitive =
    /\p{N}|[<>=±−]|\b(?:no|not|never|none|without|higher|lower|increase\w*|decrease\w*)\b|n['’]t\b|않|없|못|아니|아닌|높|낮|증가|감소|(?:^|\s)안\s/iu;
  return {
    before: oldText,
    after: newText,
    separate: before.length > after.length || sensitive.test(oldText) || sensitive.test(newText),
  };
}

export { reviewCandidateKey, recordedReviewEdit };
export type { ReviewEdit };
