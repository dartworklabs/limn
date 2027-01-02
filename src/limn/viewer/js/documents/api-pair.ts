// ------------------------------------------------ Translation pair: its requests
// The pair paths (docs/handbook/api.md §번역 짝 문서): where a point or a line range of one document stands in the other
// (GET /api/pair-place), a page of the lag list (GET /api/pair), and the link switch (POST /api/pair-link). Each names
// its document in the query as withDocQuery() does.
import { API_WAIT, api } from '../platform/api.ts';
import { withDocQuery } from './state.ts';

// How many lag rows one GET /api/pair asks for.
const LAG_PAGE_ROWS = 200;

// The place in the other document of the point (page, x and y as fractions of the page) of document doc on build
// `build`. A point that carries a middle (a reading point across the page where the person pointed) and finds no text
// there (no_text_here: the column pointed at is empty at that height) is asked again at its middle, as the point stood
// before anything was pointed at. Silent: a tab switch that gets no answer stays at the remembered spot. signal ends
// the request.
async function askPlaceAtPoint(
  doc: string,
  point: { page: number; x: number; y: number; middle?: number },
  build: string,
  signal?: AbortSignal,
): Promise<PairPlaceAnswer> {
  const ask = async (x: number) => {
    const query = '?page=' + point.page + '&x=' + x + '&y=' + point.y + '&pdf_build=' + encodeURIComponent(build);
    return (
      await api('GET /api/pair-place', { query: withDocQuery(query, doc), what: '짝 자리 찾기', silent: true, signal })
    ).data;
  };
  const answer = await ask(point.x);
  return point.middle === undefined || answer.level !== 'none' || answer.reason !== 'no_text_here'
    ? answer
    : ask(point.middle);
}
// The place in the other document of a line range of document doc.
async function askPlaceOfLines(doc: string, range: PairRange) {
  const query = '?file=' + encodeURIComponent(range.file) + '&lo=' + range.lo + '&hi=' + range.hi;
  return (await api('GET /api/pair-place', { query: withDocQuery(query, doc), what: '짝 자리 찾기' })).data;
}
// The pair of document doc with the page of its lag list that starts at offset. Silent: the lag section says itself
// what it could not read.
async function readPair(doc: string, offset: number) {
  const query = '?offset=' + offset + '&limit=' + LAG_PAGE_ROWS;
  return (await api('GET /api/pair', { query: withDocQuery(query, doc), what: '원문이 앞선 문단 읽기', silent: true }))
    .data;
}
// The source the link switch's failures are said under: a later press that is answered clears them (sourceOk).
const PAIR_LINK_SOURCE = 'pair-link';
// Switches the link of document doc's pair to linked: the changed pair's facts, or the body of a refusal the switch
// says itself - not allowed (403), the state written but pins.md not (500), the state file unreadable (503).
async function setLink(doc: string, linked: boolean) {
  return (
    await api('POST /api/pair-link', {
      query: withDocQuery('', doc),
      body: { doc, linked },
      what: '번역 짝 연결 바꾸기',
      expect: [403, 500, 503],
      source: PAIR_LINK_SOURCE,
      wait: API_WAIT.SAVE,
    })
  ).data;
}

export { askPlaceAtPoint, askPlaceOfLines, readPair, setLink, PAIR_LINK_SOURCE };
