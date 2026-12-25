// Takes the comments out of the viewer's built script, leaving every other byte - code and layout - as the modules have it
// (docs/adr/0098-comments-stay-in-the-sources.md, docs/handbook/viewer.md §뷰어 규칙을 바꿀 때).
//
// The browser downloads and reads the script on every new version, and more than a third of it was comments nobody reads
// there. Only comments go: names, line breaks and indentation stay, so a function read in the built script is the module's
// own, and a test or a stack trace finds it as written. A line that held nothing but a comment goes with it.
//
// A licence notice stays: a comment that opens with `!` (`/*! ... */`, `//! ...`) or names @license, @licence, @preserve
// or @copyright, as bundlers read it.
//
// The parser is TypeScript's own, as for strip_types.mjs: what looks like a comment inside a string, a template or a
// regular expression is part of a token and is never looked at.
import ts from 'typescript';

const NOTICE = /^\/[/*]!|@(?:licen[sc]e|preserve|copyright)\b/;

/**
 * The white space and comments between two tokens (`gap`) without the comments that are no notice. A gap that broke the
 * line still does, since a line's end can end a statement, and two tokens a comment held apart stay apart.
 * @param {string} gap
 * @param {{pos: number, end: number}[]} comments where the comments stand in gap
 * @param {boolean} atStart whether the gap opens the script
 */
function withoutComments(gap, comments, atStart) {
  let kept = '';
  let from = 0;
  let removed = false;
  for (const { pos, end } of comments) {
    if (NOTICE.test(gap.slice(pos, end))) continue;
    removed = true;
    kept += gap.slice(from, pos);
    from = end;
    // The line's own start and its end go with a comment that had the line to itself.
    const lineStart = kept.lastIndexOf('\n') + 1;
    const nextLine = /^[ \t]*\n/.exec(gap.slice(end));
    if (nextLine && !kept.slice(lineStart).trim() && (lineStart > 0 || atStart)) {
      kept = kept.slice(0, lineStart);
      from = end + nextLine[0].length;
    } else if (nextLine) {
      kept = kept.trimEnd();
      from = end + nextLine[0].length - 1;
    }
  }
  if (!removed) return gap;
  kept += gap.slice(from);
  if (/[\n\r\u2028\u2029]/.test(gap) && !kept.includes('\n')) return kept + '\n';
  return kept || atStart ? kept : ' ';
}

/**
 * The script without its comments. Throws on a script that does not parse.
 * @param {string} code
 * @returns {string}
 */
export function stripComments(code) {
  const file = ts.createSourceFile('viewer.js', code, ts.ScriptTarget.ESNext, true, ts.ScriptKind.JS);
  // parseDiagnostics is not in TypeScript's declared API, but it is where a syntax error is reported without a program.
  for (const { start, messageText } of /** @type {any} */ (file).parseDiagnostics || []) {
    const { line } = file.getLineAndCharacterOfPosition(start);
    throw new SyntaxError(`${line + 1}: ${ts.flattenDiagnosticMessageText(messageText, '\n')}`);
  }
  /** @type {string[]} */
  const out = [];
  let at = 0;
  const visit = (/** @type {ts.Node} */ node) => {
    if (node.kind >= ts.SyntaxKind.FirstJSDocNode && node.kind <= ts.SyntaxKind.LastJSDocNode) return;
    const children = node.getChildren(file);
    if (children.length) return children.forEach(visit);
    const start = node.getStart(file);
    if (node.kind !== ts.SyntaxKind.EndOfFileToken && start === node.end) return; // an empty list, a missing token
    const gap = code.slice(at, start);
    if (gap.includes('/')) {
      const comments = [
        ...(ts.getTrailingCommentRanges(code, at) || []),
        ...(ts.getLeadingCommentRanges(code, at) || []),
      ];
      const placed = new Map(comments.map(({ pos, end }) => [pos, { pos: pos - at, end: end - at }]));
      const inOrder = [...placed.values()].sort((a, b) => a.pos - b.pos);
      out.push(withoutComments(gap, inOrder, at === 0));
    } else out.push(gap);
    out.push(code.slice(start, node.end));
    at = node.end;
  };
  visit(file);
  return out.join('');
}
