/** Inspect an image or diagram without changing the document scroll, zoom or pin selection. */
import { translate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { findAll } from '../platform/dom.ts';

function figureButton(label: string, action: () => void, icon?: string) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn-sm btn-ghost';
  if (icon) {
    button.classList.add('btn-icon');
    button.setAttribute('aria-label', label);
    button.dataset.tip = label;
    setHtml(button, html`${lucideIcon(icon)}`);
  } else button.textContent = label;
  button.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    action();
  });
  return button;
}

function figureSwitch(active: number, change: (at: number) => void) {
  const group = document.createElement('span');
  group.className = 'md-versions seg';
  const buttons = [translate('이전'), translate('이후')].map((label, at) => {
    const button = figureButton(label, () => {
      buttons.forEach((item, index) => item.setAttribute('aria-pressed', String(index === at)));
      change(at);
    });
    button.classList.add(at ? 'md-after' : 'md-before');
    button.setAttribute('aria-pressed', String(active === at));
    group.append(button);
    return button;
  });
  return group;
}

// A pair occupies one change in the navigator. Its own width determines whether both sides fit.
function pairFigures(before: HTMLElement, after: HTMLElement) {
  const pair = document.createElement('span');
  pair.className = 'md-pair';
  pair.dataset.side = '1';
  after.replaceWith(pair);
  pair.append(
    figureSwitch(1, (at) => {
      pair.dataset.side = String(at);
    }),
  );
  for (const [index, figure] of [before, after].entries()) {
    const side = document.createElement('span');
    side.className = 'md-version';
    const label = document.createElement('span');
    label.className = 'md-caption';
    label.textContent = translate(index ? '이후' : '이전');
    side.append(label, figure);
    pair.append(side);
  }
}

type FigureCopy = () => SVGSVGElement | HTMLImageElement | null;
const copies = new WeakMap<HTMLElement, FigureCopy>();

function enlargeButton(host: HTMLElement, copy: FigureCopy) {
  copies.set(host, copy);
  const button = figureButton(
    translate('그림 확대'),
    () => {
      const pair = host.closest('.md-pair');
      const versions = pair
        ? findAll(pair, '.md-version > *', HTMLElement).filter((element) => copies.has(element))
        : [host];
      inspectFigures(versions, versions.indexOf(host));
    },
    'search',
  );
  button.classList.add('md-enlarge');
  return button;
}

function preparePictures(root: HTMLElement) {
  for (const box of findAll(root, '.md-pic', HTMLElement)) {
    const image = box.querySelector('img');
    if (!image || box.closest('a') || copies.has(box)) continue;
    // Keep the pin target of a small inline thumbnail unobstructed.
    const size = () => box.classList.toggle('md-thumbnail', image.naturalWidth < 96);
    if (image.complete) size();
    else image.addEventListener('load', size, { once: true });
    box.append(
      enlargeButton(box, () => {
        const copy = new Image();
        copy.alt = image.alt;
        copy.src = image.src;
        return copy;
      }),
    );
  }
}

function inspectFigures(versions: HTMLElement[], at: number) {
  const dialog = document.createElement('dialog'),
    tools = document.createElement('div'),
    viewport = document.createElement('div'),
    stage = document.createElement('div'),
    ratio = document.createElement('output');
  dialog.className = 'md-inspect';
  dialog.setAttribute('aria-label', translate('그림 확대'));
  tools.className = 'md-inspect-tools';
  viewport.className = 'md-inspect-view';
  viewport.tabIndex = 0;
  stage.className = 'md-inspect-stage';
  viewport.append(stage);
  function show(index: number) {
    const graphic = copies.get(versions[index])?.();
    if (graphic) stage.replaceChildren(graphic);
    else stage.textContent = translate('그림을 불러오지 못했습니다.');
  }
  let zoom = 1;
  function scale(by: number) {
    const x = (viewport.scrollLeft + viewport.clientWidth / 2) / stage.offsetWidth,
      y = (viewport.scrollTop + viewport.clientHeight / 2) / stage.offsetHeight;
    zoom = Math.min(5, Math.max(1, zoom + by));
    ratio.textContent = zoom * 100 + '%';
    stage.style.width = stage.style.height = ratio.textContent;
    viewport.scrollLeft = stage.offsetWidth * x - viewport.clientWidth / 2;
    viewport.scrollTop = stage.offsetHeight * y - viewport.clientHeight / 2;
    minus.disabled = zoom === 1;
    plus.disabled = zoom === 5;
  }
  const minus = figureButton(translate('축소'), () => scale(-0.5), 'minus'),
    plus = figureButton(translate('확대'), () => scale(0.5), 'plus'),
    close = figureButton(translate('닫기'), () => dialog.close(), 'x');
  if (versions.length === 2) tools.append(figureSwitch(at, show));
  tools.append(minus, ratio, plus, close);
  dialog.append(tools, viewport);
  // Keep document shortcuts out of the modal. The browser handles Escape and focus return.
  dialog.addEventListener('keydown', (event) => event.stopPropagation());
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
  document.body.append(dialog);
  show(at);
  dialog.showModal();
  scale(0);
  close.focus({ preventScroll: true });
}
export { preparePictures, pairFigures, enlargeButton, figureButton };
