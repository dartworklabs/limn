// The reference window lives in the uncovered manuscript rectangle. Each link starts
// beside its source, regardless of how the reader arranged the previous preview.
import { translate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { popoverFreeArea } from './view-area.ts';

type Box = Pick<DOMRect, 'left' | 'top' | 'width' | 'height'>;
const gap = 8;
function room(): Box {
  const area = popoverFreeArea();
  return {
    left: area.left + gap,
    top: area.top + gap,
    width: area.right - area.left - 2 * gap,
    height: area.bottom - area.top - 2 * gap,
  };
}

function bounded(box: Box, area: Box): Box {
  const width = Math.min(area.width, box.width);
  const height = Math.min(area.height, box.height);
  return {
    width,
    height,
    left: Math.max(area.left, Math.min(box.left, area.left + area.width - width)),
    top: Math.max(area.top, Math.min(box.top, area.top + area.height - height)),
  };
}

function place(panel: HTMLElement, box: Box) {
  const { width, height, left, top } = box;
  Object.assign(panel.style, { width: width + 'px', height: height + 'px', left: left + 'px', top: top + 'px' });
}

function positionReference(panel: HTMLElement, source: HTMLElement) {
  const area = room(),
    bounds = source.getBoundingClientRect();
  const below = area.top + area.height - bounds.bottom - gap,
    above = bounds.top - gap - area.top;
  const width = Math.min(area.width, Math.max(760, area.width * 0.9));
  const height = Math.min(area.height * 0.9, Math.max(above, below));
  // For a link halfway down a column, the space beside it can show much more of the target.
  const before = bounds.left - gap - area.left;
  const after = area.left + area.width - bounds.right - gap;
  const sideWidth = Math.min(width, Math.max(before, after));
  const sideHeight = area.height * 0.9;
  if (sideWidth >= Math.max(320, width * 0.68) && sideHeight >= 100 && sideWidth * sideHeight > width * height * 1.1) {
    const left = after >= before ? bounds.right + gap : bounds.left - gap - sideWidth;
    const top = bounds.top + (bounds.height - sideHeight) / 2;
    place(panel, bounded({ left, top, width: sideWidth, height: sideHeight }, area));
    return true;
  }
  if (width < 172 || height < 100) return false;
  const left = Math.max(area.left, Math.min(bounds.left + (bounds.width - width) / 2, area.left + area.width - width));
  place(panel, { width, height, left, top: below >= above ? bounds.bottom + gap : bounds.top - gap - height });
  return true;
}

/** A small card by its link: under it, or over it where there is no room below. */
function positionCard(panel: HTMLElement, source: HTMLElement) {
  const area = room(),
    bounds = source.getBoundingClientRect(),
    width = panel.offsetWidth,
    height = panel.offsetHeight;
  const below = bounds.bottom + gap;
  const top = below + height <= area.top + area.height ? below : bounds.top - gap - height;
  const { left, top: at } = bounded({ left: bounds.left - 2 * gap, top, width, height }, area);
  Object.assign(panel.style, { left: Math.round(left) + 'px', top: Math.round(at) + 'px' });
}
/** The most a card may take: the manuscript's uncovered width, and the taller of the rooms over and under its link. */
function cardRoom(source: HTMLElement) {
  const area = room(),
    bounds = source.getBoundingClientRect();
  const below = area.top + area.height - bounds.bottom - gap,
    above = bounds.top - gap - area.top;
  return { width: area.width, height: Math.min(area.height, Math.max(above, below)) };
}

/** An icon button of a preview's title bar. */
function referenceButton(label: string, icon: string, action: () => void) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn-ghost btn-icon';
  button.setAttribute('aria-label', label);
  setHtml(button, html`${lucideIcon(icon)}`);
  button.addEventListener('click', action);
  return button;
}

/** A card's title bar: what it shows, [쪽 보기] and [닫기]. */
function cardHead(caption: string, showPage: () => void, close: () => void) {
  const head = document.createElement('div'),
    label = document.createElement('span');
  head.className = 'ref-head';
  label.textContent = caption;
  const whole = document.createElement('button');
  whole.type = 'button';
  whole.className = 'btn-ghost btn-sm';
  whole.textContent = translate('쪽 보기');
  whole.dataset.tip = translate('이 쪽을 큰 미리보기로 엽니다');
  whole.addEventListener('click', showPage);
  head.append(label, whole, referenceButton(translate('닫기'), 'x', close));
  return head;
}

/** The part of a card that shows the page: a named region that takes the focus. */
function cardCrop(caption: string) {
  const crop = document.createElement('div');
  crop.className = 'ref-crop';
  crop.tabIndex = 0;
  crop.setAttribute('role', 'region');
  crop.setAttribute('aria-label', caption);
  return crop;
}

/** Stand a preview at a place, or as near to it as the manuscript's uncovered area lets it. Its size stays. */
function standAt(panel: HTMLElement, { left, top, width, height }: Box) {
  const box = bounded({ left, top, width, height }, room());
  Object.assign(panel.style, { left: box.left + 'px', top: box.top + 'px' });
}

/** How a preview answers the reader's hand. `grab` is called as its corner is taken and gives what a pull of so many px
 * does from there; `moved` is told that the reader has put the preview elsewhere; while `isHeld` it stays as it is. */
interface FrameHandles {
  grab: () => (byX: number, byY: number) => void;
  moved?: () => void;
  isHeld?: () => boolean;
}
/** Let the reader move a preview by its title bar and size it by its corner, with a pointer or the arrow keys. */
function bindFrameHandles(panel: HTMLElement, head: HTMLElement, { grab, moved, isHeld }: FrameHandles) {
  const grip = document.createElement('div');
  grip.className = 'ref-resize';
  grip.dataset.tip = translate('모서리를 끌어 크기 조절');
  panel.append(grip);
  head.tabIndex = 0;
  head.setAttribute('role', 'group');
  head.setAttribute('aria-label', translate('방향키로 이동, Shift와 방향키로 크기 조절'));
  const lift = () => {
    const { left, top, width, height } = panel.getBoundingClientRect();
    return (byX: number, byY: number) => {
      standAt(panel, { left: left + byX, top: top + byY, width, height });
      moved?.();
    };
  };
  head.addEventListener('keydown', (event) => {
    if (event.target !== head || event.altKey || event.ctrlKey || event.metaKey || isHeld?.()) return;
    const byX = event.key === 'ArrowLeft' ? -16 : event.key === 'ArrowRight' ? 16 : 0;
    const byY = event.key === 'ArrowUp' ? -16 : event.key === 'ArrowDown' ? 16 : 0;
    if (!byX && !byY) return;
    event.preventDefault();
    event.stopPropagation();
    (event.shiftKey ? grab() : lift())(byX, byY);
  });
  for (const handle of [head, grip]) {
    let drag: { pointer: number; x: number; y: number; pull: (byX: number, byY: number) => void } | null = null;
    handle.addEventListener('pointerdown', (event) => {
      if (
        isHeld?.() ||
        event.button !== 0 ||
        !event.isPrimary ||
        (event.target instanceof Element && event.target.closest('button'))
      )
        return;
      handle.setPointerCapture(event.pointerId);
      event.preventDefault();
      drag = {
        pointer: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        pull: handle === grip ? grab() : lift(),
      };
    });
    handle.addEventListener('pointermove', (event) => {
      if (drag?.pointer === event.pointerId) drag.pull(event.clientX - drag.x, event.clientY - drag.y);
    });
    handle.addEventListener('lostpointercapture', () => {
      drag = null;
    });
  }
}

/** The page preview's frame: moved, sized by its corner within the manuscript's uncovered area, and maximized. */
function bindReferenceFrame(
  panel: HTMLElement,
  head: HTMLElement,
  expand: HTMLButtonElement,
  refit: (apply: () => void) => void,
) {
  let restore: Box | null = null;
  function update(box: Box, area = room()) {
    if (area.width <= 0 || area.height <= 0) return;
    refit(() => place(panel, bounded(box, area)));
  }
  function toggleSize() {
    const old = restore;
    restore = old ? null : panel.getBoundingClientRect();
    update(old ?? room());
    panel.classList.toggle('ref-full', !!restore);
    expand.dataset.tip = restore ? translate('이전 크기로 복원') : translate('미리보기 최대화');
    expand.setAttribute('aria-label', expand.dataset.tip);
  }
  expand.addEventListener('click', toggleSize);
  expand.dataset.tip = translate('미리보기 최대화');
  const grab = () => {
    const { left, top, width, height } = panel.getBoundingClientRect();
    return (byX: number, byY: number) => {
      // Only the grabbed corner moves, even when the pointer goes beyond the manuscript.
      const area = room(),
        right = area.left + area.width,
        bottom = area.top + area.height;
      if (right <= left || bottom <= top) return;
      update(
        {
          left,
          top,
          width: Math.min(right - left, Math.max(Math.min(260, width), width + byX)),
          height: Math.min(bottom - top, Math.max(Math.min(156, height), height + byY)),
        },
        area,
      );
    };
  };
  bindFrameHandles(panel, head, { grab, isHeld: () => !!restore });
}

export {
  bindFrameHandles,
  bindReferenceFrame,
  cardCrop,
  cardHead,
  cardRoom,
  positionCard,
  positionReference,
  referenceButton,
  room,
  standAt,
};
