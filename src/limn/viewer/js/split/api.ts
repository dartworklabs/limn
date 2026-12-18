// ------------------------------------------------ Side by side: reading its document
// The side pane reads its document with the paths the main pane reads one with (docs/handbook/api.md): GET /api/meta
// for a PDF document's pages, GET /api/source for a Markdown or text document's lines. Nothing is said when a read
// fails: the pane says it in its own place (split/flow.ts).
import { api } from '../platform/api.ts';

// The query naming document doc, as withDocQuery() writes it.
function sideQuery(doc: string) {
  return '?doc=' + encodeURIComponent(doc);
}
async function readSideMeta(doc: string) {
  return (await api('GET /api/meta', { query: sideQuery(doc), what: '옆 칸 문서 열기', silent: true })).data;
}
// The source lines of document doc, or the refusal of a source too large to send (413).
async function readSideSource(doc: string) {
  return (await api('GET /api/source', { query: sideQuery(doc), what: '옆 칸 원문 읽기', silent: true, expect: [413] }))
    .data;
}

export { readSideMeta, readSideSource };
