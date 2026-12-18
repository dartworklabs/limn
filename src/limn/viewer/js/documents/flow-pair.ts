// ------------------------------------------------ Translation pair: the link switch's press and the redraws
// What shows the pair's facts (docs/handbook/viewer.md §여러 문서 전환) is drawn again when they move: the light poll
// calls refreshPair when a document's pair_rev moves (the link switched, the alignment or the lag list changed) and when
// the connection is lost or back, the browser's network events call it, and so does the answer to a press of the link
// switch (pressPairSwitch).
import { errText, translate, translateTemplate } from '../platform/i18n.ts';
import { isRefusal } from '../platform/api.ts';
import { lineNote } from '../platform/notices.ts';
import { NOTICE_KIND } from '../platform/tables.ts';
import { docInfo, isViewer } from './state.ts';
import { forgetPlace, touchPair } from './state-pair.ts';
import { PAIR_LINK_SOURCE, readPair, setLink } from './api-pair.ts';
import { offlineNow } from './flow-connection.ts';
import { drawDocTabs } from './view-tabs.ts';

// Redraws what shows the pair's facts: the link switch wherever it stands (drawDocTabs places it in the row, the
// documents popover and the navigation sheet). The pins are read again by the poll itself.
function refreshPair() {
  drawDocTabs();
}
window.addEventListener('online', refreshPair);
window.addEventListener('offline', refreshPair);

// Keeps facts as document doc's pair: the remembered pair place is forgotten and a pair touch counted. The partner's
// entry and the pins follow at the next light poll, whose moved pair_rev reads them again.
function keepPair(doc: string, facts: PairFacts) {
  const entry = docInfo(doc);
  if (entry) entry.pair = facts;
  forgetPlace();
  touchPair();
}
// Whether a press of the link switch is waiting for its answer: another press sends nothing until it comes.
let PAIR_PRESS = false;
// The link switch's press on document doc: turns its pair's link the other way (setLink) and draws the answer. A 500
// (pins_md_not_written) did switch it: that is said and the pair read again to show the new value. A 403 or 503 changed
// nothing: the status line says why, and the switch stays as it was. Nothing is sent for the viewer role, while the
// connection is lost (offlineNow) or while a press is waiting.
async function pressPairSwitch(doc: string) {
  const entry = docInfo(doc),
    facts = entry && entry.pair;
  if (!facts || PAIR_PRESS || isViewer() || offlineNow()) return;
  PAIR_PRESS = true;
  try {
    const answer = await setLink(doc, !facts.linked);
    if (!isRefusal(answer)) keepPair(doc, answer);
    else if (answer.reason === 'pins_md_not_written') {
      lineNote(errText(answer), NOTICE_KIND.WARN, null, { literal: true, source: PAIR_LINK_SOURCE });
      keepPair(doc, (await readPair(doc, 0)).pair);
    } else
      lineNote(
        translateTemplate('{what} 실패', { what: translate('번역 짝 연결 바꾸기') }) + ' — ' + errText(answer),
        NOTICE_KIND.ERR,
        null,
        { literal: true, source: PAIR_LINK_SOURCE },
      );
  } catch (error) {
    // said by api() (a request that got no answer); a pair read again that failed is left to the next light poll
  } finally {
    PAIR_PRESS = false;
    refreshPair();
  }
}

export { refreshPair, pressPairSwitch };
