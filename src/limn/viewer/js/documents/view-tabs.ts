// ------------------------------------------- Multiple documents - list/tabs/links (docs/handbook/domain.md §여러 문서)
import {
  DOC,
  DOCS,
  COARSE_POINTER_QUERY,
  OPEN_ALL,
  imeKey,
  isFigureKind,
  setDefaultDoc,
  setDocs,
  META,
  numbersParagraphs,
} from '../app/state.ts';
import { type Html, html, lucideIcon, setHtml } from '../platform/markup.ts';
import { LANG, translateTemplate, translate } from '../platform/i18n.ts';
import { prefs } from '../platform/prefs.ts';
import { api } from '../platform/api.ts';
import { hideTip } from '../platform/tooltip.ts';
import { onFontsIn } from '../platform/fonts.ts';
import { $, $$, eventElement, findAll, findElement, findMaybe, focusedElement, isDisabled } from '../platform/dom.ts';
import { docInfo, pdoc, isMarkdownDoc } from './state.ts';
import { pageNavigation, markdownSurface, documentNavigation, splitPane } from './state-seams.ts';
import { VIEW_MODE } from '../app/rules-tables.ts';
import { drawMenuSwitch, drawSheetSwitch, pairSource, placeRowSwitch, rowSwitch } from './view-pair-switch.ts';
function multiDoc() {
  return DOCS.length > 1;
}
function hashDoc() {
  const match = /(?:^#|[#&])doc=([a-z0-9-]{1,24})(?:&|$)/.exec(window.location.hash || '');
  return match ? match[1] : null;
}
// The pin the address names (#doc=<key>&pin=<n>), or null: a one-shot link, which pins/flow-notification.ts takes out of
// the address and follows.
function hashPin() {
  const match = /(?:^#|[#&])pin=(\d{1,9})(?:&|$)/.exec(window.location.hash || '');
  return match ? +match[1] : null;
}
// The document the address names for the side pane (&side=<key>, split/flow.ts), or null.
function hashSide() {
  const match = /(?:^#|[#&])side=([a-z0-9-]{1,24})(?:&|$)/.exec(window.location.hash || '');
  return match ? match[1] : null;
}
// The address of the documents on screen: #doc=<main>, and &side=<side> while the side pane shows one. Pure.
function docHash(doc: string | null, side: string | null) {
  return '#doc=' + doc + (side ? '&side=' + side : '');
}
// Puts #doc=<key> in the address (several documents only) without a new history entry, keeping the entry's state - the
// back layer's pushed entry must stay recognizable after a document switch. The &side= is the side pane's own document
// (splitPane().sideDoc()) - not the one the address had: a step back to an older entry or a link's new entry names
// what the pane shows - and before the pane boots, the address's own while it names a document.
function setHash(doc: string | null) {
  const shown = splitPane().sideDoc(),
    side = shown === undefined ? hashSide() : shown;
  writeHash(docHash(doc, side && docInfo(side) ? side : null));
}
// Puts the side pane's document in the address beside the main one (null takes it out), as setHash does. An address that
// still names a pin is left to the listener that takes the pin out of it (hashPin).
function setSideHash(side: string | null) {
  if (hashPin()) return;
  writeHash(docHash(DOC, side));
}
function writeHash(hash: string) {
  if (!multiDoc()) return;
  if (window.location.hash !== hash)
    window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search + hash);
}
// The document shown first: URL hash (link sharing/reload) > the last document viewed on this device > the first
// document.
function initialDoc() {
  const fromHash = hashDoc();
  if (fromHash && docInfo(fromHash)) return fromHash;
  const last = prefs().lastDoc;
  if (typeof last === 'string' && last && docInfo(last)) return last;
  return DOCS.length ? DOCS[0].key : null;
}
/** Reads the document list into DOCS and answers whether it was read; unread, DOCS is empty. */
async function loadDocs(): Promise<boolean> {
  let read = true;
  try {
    const answer = (await api('GET /api/docs', { what: '문서 목록', silent: true })).data;
    setDocs(Array.isArray(answer.docs) ? answer.docs : []);
    setDefaultDoc(answer.default || (DOCS[0] && DOCS[0].key) || 'main');
  } catch (error) {
    setDocs([]);
    read = false;
  }
  document.body.classList.toggle('docs-multi', multiDoc());
  $('#all-docs').hidden = !multiDoc();
  return read;
}
function docCount(doc: string) {
  return OPEN_ALL.filter((pin) => pdoc(pin) === doc).length;
}
// A document's build state in the documents lists: a spinner while it builds, else a dot when its manuscript is newer
// than its PDF; null for neither.
function docState(entry: DocEntry) {
  return entry.building
    ? html`<span class="spin" aria-label="빌드 중"></span>`
    : entry.stale_build
      ? html`<span class="ddot" aria-label="원고 수정됨"></span>`
      : null;
}
// A document's marks in the documents list: its build state (docState), view-only 'PDF', figure '그림', and its
// open-pin count.
function docBadge(entry: DocEntry) {
  const openCount = docCount(entry.key);
  const pdf = entry.view_only ? html`<span class="badge dvo" aria-label="보기 전용">PDF</span>` : '';
  const figure = isFigureKind(entry.kind)
    ? html`<span class="badge dfig" aria-label="${translate('그림 문서')}">${translate('그림')}</span>`
    : '';
  return html`${docState(entry)}${pdf}${figure}<span class="badge badge-secondary dcnt${openCount ? '' : ' z'}" aria-label="${translateTemplate('열린 핀 {n}', { n: openCount })}">${openCount}</span>`;
}
// A document link's description: name, path, what kind of document it is, and its build state. The link is user text
// (translate="no", the name), so the UI words are translated here.
function docTip(entry: DocEntry) {
  return (
    entry.name +
    ' · ' +
    entry.path +
    (entry.view_only ? translate(' · 보기 전용 PDF(줄 번호 없이 쪽·영역으로 핀을 남깁니다)') : '') +
    (isFigureKind(entry.kind)
      ? ' · ' + translate('그림 문서(드래그하면 요소와 그 요소를 그린 코드 줄을 찾습니다)')
      : '') +
    (numbersParagraphs(entry.kind) ? ' · ' + translate('위치 번호는 문단 번호입니다') : '') +
    (entry.building
      ? translate(' · 빌드 중')
      : entry.stale_build
        ? translate(' · 원고가 이 PDF보다 새롭습니다(그 탭에서 [PDF 재빌드])')
        : '')
  );
}
// The marks of a document link: its name (.lbl, trimmed to its cap height by CSS as the view tabs' words) and page
// count.
function docLinkInner(entry: DocEntry) {
  const count = entry.n_pages
    ? html`<span class="doc-link-count">${translateTemplate('{n}쪽', { n: entry.n_pages })}</span>`
    : '';
  return html`<span class="lbl">${entry.name}</span>${count}${entry.key === DOC ? lucideIcon('chevron-down') : ''}`;
}
// What a link's or a popover row's inside was last drawn from, so a redraw that changes nothing writes nothing.
const DOC_DRAWN: WeakMap<Element, string> = new WeakMap();
// Sets the inside of an element to `markup`, drawn from key - unless it was drawn from key already. The element itself
// stays: one that has the focus keeps it, and no focusout or focusin is sent.
function docInner(element: Element, markup: Html, key: string) {
  if (DOC_DRAWN.get(element) === key) return;
  setHtml(element, markup);
  DOC_DRAWN.set(element, key);
}
// Sets attribute `name` of an element to `value` when it is not that already (an unchanged write still reaches the
// MutationObservers).
function setAttributeIfChanged(element: Element, name: string, value: string) {
  if (element.getAttribute(name) !== value) element.setAttribute(name, value);
}
/** Name the physical pane beside the document name, leaving the name itself intact in both lists. */
function tabPane(button: HTMLElement, key: string, side: string | null | undefined) {
  const main = key === DOC,
    marker = findMaybe(button, '.tab-pane', HTMLElement);
  if (!side || (!main && key !== side)) {
    marker?.remove();
    return;
  }
  const stacked = document.body.classList.contains('split-stack'),
    position =
      main && key === side
        ? translate('양쪽')
        : stacked
          ? main
            ? translate('위')
            : translate('아래')
          : main
            ? translate('왼쪽')
            : translate('오른쪽');
  if (marker?.textContent === position) return;
  const label = marker || document.createElement('span');
  label.className = 'tab-pane';
  label.textContent = position;
  if (!marker) findElement(button, '.lbl, .dp-t', HTMLElement).after(label);
}
/** Keep the main underline, mark both locations and refit the tabs when the panes change.
 * While the changes view covers the panes, restore the ordinary tab descriptions and shortcuts. */
function drawTabHints() {
  const side = document.body.classList.contains('revision-open') ? null : splitPane().sideDoc(),
    tabs = $('#doc-links');
  for (const list of [tabs, $('#doc-pop-list')]) {
    if (list !== tabs && $('#doc-pop').hidden) continue;
    findAll(list, ':scope>[data-doc]', HTMLElement).forEach((button, index) => {
      const entry = DOCS[index],
        tools = list === tabs && entry.key === DOC ? ' · ' + translate('문서 도구') : '';
      tabPane(button, entry.key, side);
      if (!side) {
        button.removeAttribute('data-tip');
        button.removeAttribute('aria-keyshortcuts');
        if (list === tabs) setAttributeIfChanged(button, 'title', docTip(entry) + tools);
        return;
      }
      const hint = translate('원하는 칸으로 끌어 놓으세요. Shift+클릭 또는 Shift+Enter로 옆 칸에 엽니다.'),
        shown = side === entry.key ? translate('옆 칸에 표시 중') + ' · ' : '';
      button.removeAttribute('title');
      setAttributeIfChanged(button, 'aria-keyshortcuts', 'Shift+Enter');
      setAttributeIfChanged(button, 'data-tip', shown + hint + (list === tabs ? ' · ' + docTip(entry) + tools : ''));
    });
  }
  docFit();
}
/** Keep focus on the chosen document across redraws and update hints for both panes. */
// Draws the document choosers: the select, the nav bar's links, the phone's position button (drawPos), an open
// navigation sheet's rows and an open documents popover's. A document's name is user text (translate="no"); the UI
// words beside it (build state, page count, the description) are translated here. With the same documents in the same
// order (a redraw by polling) each link is updated in place - only what changed - so a link or [+N] (#doc-more, after
// the links) that has the focus keeps the same node; otherwise the links are made again in front of [+N] and a link
// that had the focus gives it to its document's new link. Then the row is fitted (docFit).
function drawDocTabs() {
  const box = $('#doc-select');
  setHtml(
    box,
    html`${DOCS.map((entry) => html`<option translate="no" value="${entry.key}">${entry.name}${entry.building ? translate(' · 빌드 중') : entry.stale_build ? translate(' · 원고 수정됨') : ''}</option>`)}`,
  );
  if (DOC) box.value = DOC;
  const row = $('#doc-links'),
    more = $('#doc-more'),
    had = focusedElement(),
    old = findAll(row, ':scope>[data-doc]', HTMLElement);
  const same = old.length === DOCS.length && old.every((link, index) => link.dataset.doc === DOCS[index].key);
  let was: string | null | undefined = null;
  if (!same) {
    was = had && had !== more && row.contains(had) ? had.dataset.doc : null;
    old.forEach((link) => link.remove());
    const links = document.createElement('div');
    setHtml(
      links,
      html`${DOCS.map((entry) => html`<button translate="no" data-act="doc" data-doc="${entry.key}"></button>`)}`,
    );
    more.before(...links.children);
  }
  findAll(row, ':scope>[data-doc]', HTMLElement).forEach((link, index) => {
    const entry = DOCS[index];
    setAttributeIfChanged(link, 'aria-current', entry.key === DOC ? 'page' : 'false');
    if (entry.key === DOC) {
      setAttributeIfChanged(link, 'aria-haspopup', 'dialog');
      setAttributeIfChanged(link, 'aria-controls', 'more');
    } else {
      link.removeAttribute('aria-haspopup');
      link.removeAttribute('aria-controls');
    }
    docInner(
      link,
      docLinkInner(entry),
      entry.name + '\u0001' + (entry.n_pages || '') + (entry.key === DOC ? 'on' : ''),
    );
  });
  drawPos();
  if (!$('#doc-pop').hidden) drawDocMenu();
  drawTabHints();
  const back = was
    ? findAll(row, ':scope>[data-doc]', HTMLElement).find((link) => link.dataset.doc === was && !link.hidden)
    : null;
  if (back) back.focus({ preventScroll: true });
  if ($('#nav-sheet').open) drawDocsMenu();
  splitPane().docsDrawn(); // the side pane's head follows the document on screen and its pair (split/flow.ts)
}

// ---- The document row's fit (docs/handbook/viewer.md §문서 링크가 넘칠 때)
// Which links the row shows, as indices into `widths` (the links' widths; gap the row's gap): every one when they all
// fit room, else the first shownCount in order with [+N] after them (moreWidth(count): its width saying that count),
// shownCount as large as fits, and the current document's link (index `current`, -1 for none) always among them: when
// it would be hidden it takes the last place shown. None ([]) when not even one link and [+N] fit: the row is then a
// single chooser (docFit). Pure.
function docTabsShown(
  widths: number[],
  gap: number,
  current: number,
  room: number,
  moreWidth: (count: number) => number,
) {
  const count = widths.length,
    all = widths.map((_, index) => index),
    width = (indices: number[]) =>
      indices.reduce((sum, index) => sum + widths[index], 0) + gap * Math.max(0, indices.length - 1),
    fits = (x: number) => x <= room + 0.01;
  if (fits(width(all))) return all;
  for (let shownCount = count - 1; shownCount >= 1; shownCount--) {
    const shown = all.slice(0, shownCount);
    if (current >= shownCount) shown[shownCount - 1] = current;
    if (fits(width(shown) + gap + moreWidth(count - shownCount))) return shown;
  }
  return [];
}
// How the chooser stands when no link and [+N] fit together: 'name' - the current document's name, shortened to an
// ellipsis as room needs - when room holds the whole name or at least the chooser's own width (chrome: padding, gap,
// chevron) and three em of name; else 'icon'. Pure.
function docChooser(room: number, full: number, chrome: number, fontSize: number) {
  return room + 0.01 >= Math.min(full, chrome + 3 * fontSize) ? 'name' : 'icon';
}
let DOC_FIT = ''; // the row's last fit: a measure that changes nothing writes nothing and re-fits nothing
// Fits the nav bar's document row to the room the bar leaves it, down a ladder in which nothing is ever cut: (a) as
// many whole links as fit, in DOCS order, the current one always among them, and [+N] for the N left out (docTabsShown)
// - or every link and no button; (b) when not even the current link and [+N] fit: one chooser, [+N]'s button
// (#doc-more, data-fit="name"), saying the current document's name - ellipsis as needed - and opening the same popover;
// (c) when (b) could not show three em of the name: the same chooser as an icon (data-fit="icon"). The room is the
// bar's content width less every other control at its own width and the gaps between them, three of them counted as
// they would stand: the search at its folded magnifier (the field gives way before the links, as it gives way before
// every neighbour - searchFit takes what the row leaves), and at their whole widths the paper's name (up to its
// max-width: the links give way before it is shortened) and the short band's status line (it gives way last). The row's
// least width is its content's (frame.css), so below (c) the bar's neighbours give way instead, each only after the row
// is down to its icon: the paper's name shortens (it may shrink), and the short band's status line - which never
// shrinks, as the search measures it whole - drops its words, whole or not at all: a stub of one or two letters would
// say less than nothing (its icon and action stay, and its spoken label is its own node). Measured with every link
// shown, then each hidden or shown whole. Nothing that has the focus is hidden to be measured (a hidden control loses
// it): the links are measured all shown, the button where it stands; a link or the button that has the focus and is
// left out gives it to the button or the current link. When the fit changes the search is fitted again; an open popover
// is placed again under its button (which may have moved), or shuts when the button has gone.
// Reserve the split control's width even when tabs fold. The translation pair's link
// switch (documents/view-pair-switch.ts), while the document on screen is in a pair, stands beside the source link and
// shows only with it: the source link is measured with the switch's width, its margins and one gap more, and where the
// source link is folded the switch moves to the top of the popover. Where the row is not drawn (the phone, one
// document) nothing is.
/** Fit whole tabs. During a split, omit page counts or stack location labels on a tablet only if more tabs fit. */
function docFit() {
  const row = $('#doc-links'),
    more = $('#doc-more'),
    bar = $('#doc-nav'),
    label = findElement(more, '.lbl', Element),
    tabs = findAll(row, ':scope>[data-doc]', HTMLElement),
    pairButton = rowSwitch(),
    pixels = (value: string) => parseFloat(value) || 0,
    had = document.activeElement;
  let fit = '',
    drop = false;
  const statusLine = $('#status');
  statusLine.classList.remove('st-words-off'); // measured with its words; dropped again below when they do not fit
  row.classList.remove('omit-counts');
  if (row.getClientRects().length && tabs.length > 1) {
    const barStyle = getComputedStyle(bar),
      rowStyle = getComputedStyle(row);
    // its whole width: laid out for the moment as it would stand unshrunk (up to its max-width), to the fraction of a
    // pixel
    const whole = (control: HTMLElement) => {
      control.style.flex = 'none';
      const x = control.getBoundingClientRect().width;
      control.style.flex = '';
      return x;
    };
    let used = 0,
      controls = 0;
    for (const control of findAll(bar, ':scope>*', HTMLElement)) {
      if (control === row || !control.getClientRects().length) continue;
      const style = getComputedStyle(control);
      if (style.position === 'fixed') continue;
      controls++;
      if (control.id === 'doc-search') {
        used += pixels(getComputedStyle($('#search-open')).width);
        continue;
      } // its margin is the bar's one flexible gap
      if (control.id === 'paper-identity' || control.id === 'status') used += whole(control);
      else used += control.getBoundingClientRect().width;
      if (!control.matches('#nav-page,#nav-side,#view-switch'))
        used += pixels(style.marginLeft) + pixels(style.marginRight);
    } // these controls can follow or own the flexible gap
    const room =
      bar.clientWidth -
      pixels(barStyle.paddingLeft) -
      pixels(barStyle.paddingRight) -
      pixels(barStyle.columnGap) * controls -
      used -
      pixels(rowStyle.marginLeft) -
      pixels(rowStyle.marginRight);
    tabs.forEach((link) => {
      link.hidden = false;
    });
    if (pairButton) pairButton.hidden = false;
    const moreStyle = getComputedStyle(more),
      // the button's width counts its margins (frame.css)
      moreMargins = pixels(moreStyle.marginLeft) + pixels(moreStyle.marginRight);
    const widths = tabs.map((link) => link.getBoundingClientRect().width),
      gap = pixels(rowStyle.columnGap),
      seen = new Map<number, number>(),
      was = more.hidden;
    const sourceIndex = pairButton ? tabs.findIndex((link) => link.dataset.doc === pairSource()) : -1;
    let pairWidth = 0;
    if (pairButton && sourceIndex >= 0) {
      const pairStyle = getComputedStyle(pairButton);
      pairWidth =
        pairButton.getBoundingClientRect().width + pixels(pairStyle.marginLeft) + pixels(pairStyle.marginRight) + gap;
      widths[sourceIndex] += pairWidth;
    }
    const showAs = (mode: string, text: string) => {
      more.dataset.fit = mode;
      label.textContent = text;
      more.style.maxWidth = '';
    };
    const width = (mode: string, text: string) => {
      showAs(mode, text);
      more.hidden = false;
      const x = more.getBoundingClientRect().width + moreMargins;
      more.hidden = was;
      return x;
    };
    const moreWidth = (count: number) => {
      const known = seen.get(count);
      if (known !== undefined) return known;
      const measured = width('more', '+' + count);
      seen.set(count, measured);
      return measured;
    };
    const currentIndex = Math.max(
        0,
        tabs.findIndex((link) => link.dataset.doc === DOC),
      ),
      currentEntry = docInfo(tabs[currentIndex].dataset.doc || '') || DOCS[currentIndex];
    let shown = docTabsShown(widths, gap, currentIndex, room, moreWidth);
    if (shown.length < tabs.length && row.querySelector('.tab-pane')) {
      row.classList.add('omit-counts');
      const compact = tabs.map(
          (link, index) => link.getBoundingClientRect().width + (index === sourceIndex ? pairWidth : 0),
        ),
        extra = docTabsShown(compact, gap, currentIndex, room, moreWidth);
      if (extra.length > shown.length) shown = extra;
      else row.classList.remove('omit-counts');
    }
    const hiddenCount = tabs.length - shown.length;
    let mode = 'more',
      cap = '';
    if (!shown.length) {
      const full = width('name', currentEntry.name),
        chrome = width('name', '');
      mode = docChooser(room, full, chrome, pixels(getComputedStyle(label).fontSize));
      if (mode === 'name' && full > room) cap = Math.floor(room - moreMargins) + 'px';
      drop = mode === 'icon' && bar.contains(statusLine) && width('icon', '') > room + 0.5;
    } // the short band's status line gives way: all its words
    tabs.forEach((link, index) => {
      link.hidden = !shown.includes(index);
    });
    if (pairButton) placeRowSwitch(pairButton, tabs);
    showAs(mode, mode === 'more' ? '+' + hiddenCount : mode === 'name' ? currentEntry.name : '');
    more.style.maxWidth = cap;
    if (mode === 'more') {
      more.setAttribute('aria-label', translateTemplate('+{n} 문서 더 보기', { n: hiddenCount }));
      more.removeAttribute('title');
    } else {
      more.setAttribute(
        'aria-label',
        currentEntry.name + ' — ' + translateTemplate('문서 {n}개 중 고르기', { n: DOCS.length }),
      );
      more.setAttribute('title', docTip(currentEntry));
    }
    more.hidden = mode === 'more' && !hiddenCount;
    fit = [
      mode,
      shown.map((index) => tabs[index].dataset.doc).join(),
      row.getBoundingClientRect().width,
      hiddenCount,
      cap,
      currentEntry.name,
      drop,
      pairButton ? Math.round(pairWidth) + (pairButton.hidden ? '' : '+') : '',
    ].join('|');
  } else {
    tabs.forEach((link) => {
      link.hidden = false;
    });
    if (pairButton) placeRowSwitch(pairButton, tabs);
    more.hidden = true;
  }
  statusLine.classList.toggle('st-words-off', drop);
  const lost =
    had instanceof HTMLElement && (row.contains(had) ? had.hidden : !more.hidden ? false : $('#doc-pop').contains(had));
  if (more.hidden) closeDocMenu(false);
  if (lost) {
    const to = more.hidden ? tabs.find((link) => link.getAttribute('aria-current') === 'page') : more;
    if (to) to.focus({ preventScroll: true });
  }
  if (fit !== DOC_FIT) {
    DOC_FIT = fit;
    pageNavigation().fitSearch();
  }
  drawMenuSwitch();
  placeDocMenu();
}
// Re-fits once a frame when the bar or a control beside the row changes size (the window, the pin panel, the page
// count, the status line in the short band, the search) - never on the row's own size, which the fit sets - and when a
// font arrives.
let DOC_FIT_FRAME = 0;
function docFitSoon() {
  if (!DOC_FIT_FRAME)
    DOC_FIT_FRAME = requestAnimationFrame(() => {
      DOC_FIT_FRAME = 0;
      docFit();
    });
}
if (window.ResizeObserver) {
  const observer = new ResizeObserver(docFitSoon);
  observer.observe($('#doc-nav'));
  observer.observe($('#bar1'));
  observer.observe($('#status'));
  for (const control of $$('#doc-nav>*')) if (control.id !== 'doc-links') observer.observe(control);
}
onFontsIn(docFit);
// The row is a scroll box only for how it is painted (frame.css): it never scrolls. The current link's bar reaches 1px
// under it, which a browser lets keys scroll after a press in the row (moving the links up 1px) - undone at once - and
// for which Firefox gives the row a Tab stop of its own, a ring round all the links (index.html takes it out of the Tab
// order).
$('#doc-links').addEventListener(
  'scroll',
  (event: Event) => {
    const row = event.currentTarget;
    if (row instanceof Element && (row.scrollTop || row.scrollLeft)) {
      row.scrollTop = 0;
      row.scrollLeft = 0;
    }
  },
  { passive: true },
);

// ---- The documents popover ([+N] or the chooser, docs/handbook/viewer.md §문서 링크가 넘칠 때)
// Every document in DOCS order, one row each: the current one's check, the name (user text) with its build state
// (docState), the page count and, for the first nine, the Alt+number that picks it. Choosing a row is a document link's
// click (data-act "doc": a tab switch, documents/flow-pair.ts switchDocByTab). With nine documents or more a field on
// top filters the rows by name or path. Draws the popover's rows. A redraw with the same documents in the same order
// (polling) updates each row in place - only what changed - so a focused row keeps its node and the focus, and the
// filter and the list's scroll stay.
function drawDocMenu() {
  const list = $('#doc-pop-list'),
    old = findAll(list, ':scope>*', HTMLElement);
  if (!(old.length === DOCS.length && old.every((row, index) => row.dataset.doc === DOCS[index].key)))
    setHtml(
      list,
      html`${DOCS.map((entry) => html`<button class="dp-row" role="option" data-act="doc" data-doc="${entry.key}"></button>`)}`,
    );
  findAll(list, ':scope>*', HTMLElement).forEach((row, index) => {
    const entry = DOCS[index],
      on = entry.key === DOC,
      state = entry.building ? 'spin' : entry.stale_build ? 'dot' : '';
    row.classList.toggle('on', on);
    setAttributeIfChanged(row, 'aria-selected', String(on));
    setAttributeIfChanged(row, 'tabindex', on ? '0' : '-1');
    docInner(
      row,
      html`<span class="dp-c">${on ? lucideIcon('check') : ''}</span><span class="dp-n"><span class="dp-t" translate="no">${entry.name}</span>${docState(entry)}</span><span class="dp-p">${entry.n_pages ? translateTemplate('{n}쪽', { n: entry.n_pages }) : ''}</span><span class="dp-k">${index < 9 ? 'Alt+' + (index + 1) : ''}</span>`,
      [entry.name, entry.n_pages || '', on, state, LANG].join('\u0001'),
    );
  });
  drawMenuSwitch();
  docMenuFilter();
}
// Shows the rows whose document's name or path holds the field's text (case folded, as the outline's search), and says
// so when none does.
function docMenuFilter() {
  const query = $('#doc-pop-in').value.trim().toLowerCase();
  let shown = 0;
  for (const row of findAll($('#doc-pop-list'), ':scope>*', HTMLElement)) {
    const entry = docInfo(row.dataset.doc || '');
    row.hidden = !!query && !(entry && (entry.name + ' ' + entry.path).toLowerCase().includes(query));
    if (!row.hidden) shown++;
  }
  $('#doc-pop-none').hidden = shown > 0;
}
/** Show the current choices and their pane shortcuts. Focus the filter when available, except on touch
 * where the current row takes focus so the on-screen keyboard stays out of the way. */
function openDocMenu() {
  const pop = $('#doc-pop'),
    filter = $('#doc-pop-in');
  hideTip();
  pageNavigation().closePageList(false);
  filter.hidden = DOCS.length < 9;
  filter.value = '';
  $('#doc-more').setAttribute('aria-expanded', 'true');
  pop.hidden = false;
  drawDocMenu();
  drawTabHints();
  placeDocMenu();
  const row = findMaybe(document, '#doc-pop-list [aria-selected=true]', HTMLElement);
  if (row) row.scrollIntoView({ block: 'nearest' });
  const to = !filter.hidden && !COARSE_POINTER_QUERY.matches ? filter : row || pop;
  to.focus({ preventScroll: true });
}
// Puts the open popover under its button, its left edge on the button's and inside the window by 8px, and lets it grow
// down to 8px above the window's bottom (--dp-room); its list scrolls inside that. docFit calls it after every fit, so
// the popover follows its button when the bar changes (the window, the pin panel, the outline).
function placeDocMenu() {
  const pop = $('#doc-pop'),
    more = $('#doc-more');
  if (pop.hidden) return;
  if (!more.getClientRects().length) {
    closeDocMenu(false);
    return;
  }
  const rect = more.getBoundingClientRect(),
    top = Math.round(rect.bottom) + 4,
    width = pop.offsetWidth;
  pop.style.left = Math.max(8, Math.min(Math.round(rect.left), window.innerWidth - 8 - width)) + 'px';
  pop.style.top = top + 'px';
  pop.style.setProperty('--dp-room', Math.max(0, window.innerHeight - 8 - top) + 'px');
}
// Shuts the popover; back gives the focus back to its button (Esc, a choice, Shift+Tab out of it).
function closeDocMenu(back: boolean) {
  const pop = $('#doc-pop'),
    more = $('#doc-more');
  if (pop.hidden) return;
  pop.hidden = true;
  more.setAttribute('aria-expanded', 'false');
  if (back && more.getClientRects().length) more.focus({ preventScroll: true });
}
// The button's click: opens the popover, or shuts it when it is open.
function toggleDocMenu() {
  if ($('#doc-pop').hidden) openDocMenu();
  else closeDocMenu(false);
}
// The nav bar's next stop after the popover's button, in its order (DOM order, as Tab goes): what Tab out of the
// popover lands on. Null when the button is the bar's last.
function docMenuNext() {
  const more = $('#doc-more'),
    stops = findAll($('#doc-nav'), 'button,input,select,a[href],[tabindex]', HTMLElement).filter(
      (stop) =>
        stop === more ||
        (stop.tabIndex >= 0 &&
          !isDisabled(stop) &&
          stop.getClientRects().length > 0 &&
          getComputedStyle(stop).visibility !== 'hidden'),
    );
  return stops[stops.indexOf(more) + 1] || null;
}
// Keys: ↓ on the button opens the popover (Enter and Space are its click). In the filter ↓ goes to the current row (the
// first shown when it is filtered out) and Enter chooses the first row shown; on a row ↓/↑ move one row, Home/End to
// the ends, ↑ on the first goes back to the filter. Alt+1…9 picks that document from anywhere in the popover, the
// filter too (the shortcut is otherwise not taken inside a text field). Tab leaves the popover forward: from the filter
// to the translation pair's link switch when it stands there, from the filter or the switch to the list's row, from a
// row out - the popover shuts and the focus goes to the bar's next stop after the button; Shift+Tab goes back: from a
// row to the switch, else the filter, from the switch to the filter, from the filter (or a row or the switch with no
// filter) out to the button, the popover shut. Esc is the viewer's (main.ts): it shuts the popover with the focus on
// the button.
$('#doc-more').addEventListener('keydown', (event: KeyboardEvent) => {
  if (event.key === 'ArrowDown' && !event.altKey) {
    event.preventDefault();
    if ($('#doc-pop').hidden) openDocMenu();
  }
});
$('#doc-pop').addEventListener('keydown', (event: KeyboardEvent) => {
  const target = eventElement(event),
    filter = $('#doc-pop-in');
  if (imeKey(event)) return;
  const rows = findAll($('#doc-pop-list'), ':scope>*', HTMLElement).filter((row) => !row.hidden),
    field = !filter.hidden,
    pairButton = findMaybe($('#doc-pop'), ':scope>[data-act=pair-link]:not([hidden])', HTMLElement);
  if (event.altKey && !event.ctrlKey && !event.metaKey && /^Digit[1-9]$/.test(event.code || '')) {
    const entry = DOCS[+event.code.slice(5) - 1];
    event.preventDefault();
    event.stopPropagation();
    if (entry) {
      closeDocMenu(true);
      documentNavigation().openTab(entry.key);
    }
    return;
  }
  if (event.key === 'Tab' && !event.ctrlKey && !event.altKey && !event.metaKey) {
    event.preventDefault();
    if (event.shiftKey) {
      if (pairButton && rows.some((row) => row === target)) pairButton.focus();
      else if (target !== filter && field) filter.focus();
      else closeDocMenu(true);
      return;
    }
    if (pairButton && target === filter) {
      pairButton.focus();
      return;
    }
    if ((target === filter || target === pairButton) && rows.length) {
      (rows.find((row) => row.classList.contains('on')) || rows[0]).focus();
      return;
    }
    const next = docMenuNext();
    closeDocMenu(!next);
    if (next) next.focus();
    return;
  }
  if (target === filter) {
    if (event.key === 'ArrowDown' && rows.length) {
      event.preventDefault();
      (rows.find((row) => row.classList.contains('on')) || rows[0]).focus();
    } else if (event.key === 'Enter' && rows.length) {
      event.preventDefault();
      rows[0].click();
    }
    return;
  }
  const index = rows.findIndex((row) => row === target);
  if (index < 0) return;
  if (event.key === 'ArrowUp' && index === 0 && field) {
    event.preventDefault();
    filter.focus();
    return;
  }
  const to = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: rows.length - 1 }[event.key];
  if (to === undefined) return;
  event.preventDefault();
  const row = rows[Math.max(0, Math.min(rows.length - 1, to))];
  row.focus();
  row.scrollIntoView({ block: 'nearest' });
});
$('#doc-pop-in').addEventListener('input', docMenuFilter);
// The focus moving to a control outside the popover and its button (a click on another control, a shortcut that moves
// it) shuts it; a press anywhere outside them shuts it too (the press still does what it does). Focus that goes nowhere
// (the window losing it) leaves it open.
$('#doc-pop').addEventListener('focusout', (event: FocusEvent) => {
  const to = event.relatedTarget instanceof Node ? event.relatedTarget : null;
  if (to && !$('#doc-pop').contains(to) && !$('#doc-more').contains(to)) closeDocMenu(false);
});
document.addEventListener(
  'pointerdown',
  (event) => {
    const target = event.target instanceof Node ? event.target : null;
    if (!$('#doc-pop').hidden && !$('#doc-pop').contains(target) && !$('#doc-more').contains(target))
      closeDocMenu(false);
  },
  true,
);
// Fit before the first resized paint. While the menu is open, keep its anchor until
// the observer measures the new layout, otherwise a transient fit can dismiss it.
window.addEventListener('resize', () => {
  if ($('#doc-pop').hidden) docFitSoon();
  else placeDocMenu();
});

// Draws the navigation sheet's document rows: the name and path are user text (translate="no"), the badges UI; above
// them the translation pair's link switch while the document on screen is in a pair (drawSheetSwitch). One document
// leaves the section out - there is nothing to switch to.
function drawDocsMenu() {
  drawSheetSwitch();
  $('#ns-docs').hidden = !multiDoc();
  setHtml(
    $('#ns-docs-list'),
    html`${DOCS.map((entry) => {
      const on = entry.key === DOC;
      return html`<button class="dm-item${on ? ' on' : ''}" role="option" aria-selected="${on}" data-act="doc" data-doc="${entry.key}" data-close="1"><span class="tx"><span class="nm" translate="no">${entry.name}${on ? lucideIcon('check') : ''}</span><span class="ph" translate="no">${entry.path}</span></span>${docBadge(entry)}</button>`;
    })}`,
  );
}
// The phone's position button (docs/handbook/viewer.md §모바일 레이아웃): [본문 3/25 ▾] - the document's name only with
// several documents on a 400px-or-wider phone, the reading line's page of the pages, '–/–' before they are known, and
// '변경사항' in the changes view - as {name, pages, label}; label is its accessible name. Pure but for
// translate/translateTemplate.
function posLabel(doc: string, page: number, pageCount: number, multi: boolean, wide: boolean, mode: string) {
  if (mode === VIEW_MODE.REVISIONS)
    return { name: '', pages: translate('변경사항'), label: translate('이동') + ' · ' + translate('변경사항') };
  const name = multi && wide ? doc : '',
    pageShown = pageCount ? page : '–',
    countShown = pageCount ? pageCount : '–';
  return {
    name,
    pages: pageShown + '/' + countShown,
    label: name
      ? translateTemplate('이동 · {doc} · {page} / {n}쪽', { doc: name, page: pageShown, n: countShown })
      : translateTemplate('이동 · {page} / {n}쪽', { page: pageShown, n: countShown }),
  };
}
// Draws [본문 3/25 ▾] from the document on screen, the reading line's page and the view (posLabel), with a dot when
// another document's manuscript is newer or building. The button is translate="no" (a document name), so its UI words
// are translate()'d here.
function drawPos() {
  const button = $('#btn-pos');
  if (!button) return;
  const shown = docInfo(DOC),
    pageCount = META && META.pages ? META.pages.length : 0,
    isRevisions = document.body.classList.contains('revision-open');
  const label =
    isMarkdownDoc() && !isRevisions
      ? // a Markdown document has lines, not pages
        markdownSurface().positionLabel(
          shown ? shown.name : '',
          markdownSurface().reading().at,
          markdownSurface().reading().lines.length,
          multiDoc(),
          window.innerWidth >= 400,
        )
      : posLabel(
          shown ? shown.name : '',
          pageNavigation().outlinePage() || 1,
          pageCount,
          multiDoc(),
          window.innerWidth >= 400,
          isRevisions ? VIEW_MODE.REVISIONS : VIEW_MODE.MANUSCRIPT,
        );
  $('#phone-doc-name').textContent = shown?.name || translate('문서');
  const nameSpan = $('#btn-pos-n');
  nameSpan.textContent = label.name;
  // Beside the phone's split and more buttons, keep the current page or line intact.
  // The sheet and accessible name still give the total when the counter is too long.
  const compact = multiDoc() && !isRevisions && window.innerWidth < 480;
  const omitTotal = compact && label.pages.length > (window.innerWidth < 400 ? 5 : 7);
  const position = omitTotal ? label.pages.split('/')[0] : label.pages;
  $('#btn-pos-p').textContent = position;
  button.dataset.longPosition = String(position.length > 3);
  button.setAttribute('aria-label', label.label);
  button.dataset.tip = translate('문서·보기·쪽·목차로 갑니다');
  $('#btn-pos-dot').hidden = !DOCS.some((other) => other.key !== DOC && (other.stale_build || other.building));
  // A partial title can describe a different document. Keep the full title in
  // the accessible name, and show only the location if the title cannot fit.
  nameSpan.hidden = !label.name;
  if (label.name && nameSpan.scrollWidth > nameSpan.clientWidth) nameSpan.hidden = true;
}
export {
  closeDocMenu,
  drawDocTabs,
  drawTabHints,
  docHash,
  hashDoc,
  hashPin,
  hashSide,
  initialDoc,
  loadDocs,
  multiDoc,
  setHash,
  setSideHash,
  toggleDocMenu,
  drawDocsMenu,
  drawPos,
};
