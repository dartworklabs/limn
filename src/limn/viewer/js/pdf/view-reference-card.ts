/** A card by a reference's link: a window on one picture cut from the page, which grows and shrinks with the card. */
import { translate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { watchCardZoom } from './input-card-zoom.ts';
import { cutSides, pulledView, viewAt, zoomedView } from './rules-card-size.ts';
import type { CardView, Size } from './rules-card-size.ts';
import {
  bindFrameHandles,
  cardCrop,
  cardRoom,
  positionCard,
  referenceButton,
  room,
  standAt,
} from './view-reference-frame.ts';

/** What a card shows: a paper of its own, its size in points, the size of its type, and how it is drawn again at a
 * density in canvas pixels to a point. */
interface CardPicture extends Size {
  paper: HTMLElement;
  type: number;
  sharpen: (density: number) => void;
}
/** The widest a card opens, in px, and whether a picture whose type is then too small to read is shown whole at first,
 * or at a size that can be read and scrolling. `held` is told that the reader moved, sized or zoomed the card. */
interface CardOpening {
  widest: number;
  whole: boolean;
  held: () => void;
}

const CARD_TEXT = 14, // px: the type size a card opens at, the interface's own reading size, where the picture fits
  CARD_LEAST = 11, // px: type drawn smaller is hard to read
  CARD_LARGEST = 3, // times CARD_TEXT, the largest the reader can make it
  CARD_PAD = 12, // px round the window, --space-3
  CARD_EDGES = 2 * CARD_PAD + 2, // px: the pads and the card's border
  SHARPEN_REST = 150; // ms after the last change of size

/** The most of a card's window as it opens by a link, in px, under a title bar `head` px tall. */
function openingRoom(source: HTMLElement, widest: number, head = 0): Size {
  const { width, height } = cardRoom(source);
  return { width: Math.min(widest, width) - CARD_EDGES, height: Math.max(120, height - head - CARD_EDGES) };
}

/** The scale that draws type of so many points at the size a card opens with. */
function readingScale(type: number) {
  return CARD_TEXT / type;
}

/**
 * Show a picture in the card `panel` by its link. It opens whole where its type can be read. The reader moves the card
 * by its title bar; pulling its corner, two fingers and Ctrl+wheel make the picture larger or smaller with the card. A
 * button turns between the whole picture and one that can be read, where they differ.
 */
function drawCard(
  panel: HTMLElement,
  source: HTMLElement,
  head: HTMLElement,
  caption: string,
  picture: CardPicture,
  { widest, whole: startsWhole, held }: CardOpening,
) {
  const { paper, type } = picture;
  const crop = cardCrop(caption);
  crop.append(paper);
  panel.classList.add('ref-card');
  panel.removeAttribute('style');
  panel.setAttribute('aria-label', caption);
  panel.replaceChildren(head, crop);
  document.body.append(panel);
  const opening = openingRoom(source, widest, head.offsetHeight);
  const reading = readingScale(type),
    whole = Math.min(reading, opening.width / picture.width, opening.height / picture.height),
    isLegible = whole * type >= CARD_LEAST;
  const near = startsWhole
    ? Math.max(reading, 1.5 * whole)
    : Math.max(Math.min(reading, opening.width / picture.width), CARD_LEAST / type);
  const range = { least: whole / 2, most: Math.max(near, CARD_LARGEST * reading) };
  let view: CardView = viewAt(picture, isLegible || startsWhole ? whole : near, opening),
    isPlaced = false,
    rest = 0;
  /** The most of the window on a card that the reader has taken in hand: all of the manuscript's uncovered area. */
  const wholeRoom = (): Size => {
    const { width, height } = room();
    return { width: width - CARD_EDGES, height: height - head.offsetHeight - CARD_EDGES };
  };
  /** Draw at a view, with the picture's point (x, y) at the window's top left corner. A card in the reader's hand stays
   * where its top left corner is, or moves back as far as its new size needs; any other stands by its link. */
  const show = (next: CardView, most: Size, x: number, y: number, { left, top } = panel.getBoundingClientRect()) => {
    view = next;
    paper.style.width = picture.width * view.scale + 'px';
    const cut = cutSides(picture, view);
    // A window that shows a whole side has a pixel to spare: a rounded one would scroll.
    const width = view.width + Number(!cut.across),
      height = view.height + Number(!cut.down);
    Object.assign(crop.style, {
      width: width + 'px',
      height: height + 'px',
      overflowX: cut.across ? 'auto' : 'hidden',
      overflowY: cut.down ? 'auto' : 'hidden',
    });
    // A scroll bar that takes room stands beside the picture. Where there is none for it, the side it covers scrolls.
    const besideX = crop.offsetWidth - crop.clientWidth,
      besideY = crop.offsetHeight - crop.clientHeight;
    if (besideX) crop.style.width = Math.min(most.width, width + besideX) + 'px';
    if (besideY) crop.style.height = Math.min(most.height, height + besideY) + 'px';
    if (besideX && width + besideX > most.width) crop.style.overflowX = 'auto';
    if (besideY && height + besideY > most.height) crop.style.overflowY = 'auto';
    const hides = isLegible && !cut.across && !cut.down;
    if (hides && document.activeElement === zoom) head.focus({ preventScroll: true }); // not lost with the button
    zoom.hidden = hides;
    zoom.setAttribute('aria-label', isCut() ? translate('전체 보기') : translate('확대'));
    setHtml(zoom, html`${lucideIcon(isCut() ? 'move-horizontal' : 'plus')}`);
    if (isPlaced) standAt(panel, { left, top, width: panel.offsetWidth, height: panel.offsetHeight });
    else positionCard(panel, source);
    crop.scrollLeft = x * view.scale;
    crop.scrollTop = y * view.scale;
    clearTimeout(rest);
    rest = window.setTimeout(() => {
      if (panel.isConnected) picture.sharpen(view.scale * devicePixelRatio);
    }, SHARPEN_REST);
  };
  const isCut = () => {
    const { across, down } = cutSides(picture, view);
    return across || down;
  };
  /** The picture's point at the window's top left corner. */
  const corner = () => ({ x: crop.scrollLeft / view.scale, y: crop.scrollTop / view.scale });
  const zoom = referenceButton('', 'plus', () => {
    const { x, y } = corner(),
      most = isPlaced ? wholeRoom() : opening;
    const scale = isCut()
      ? Math.max(whole, Math.min(view.width / picture.width, view.height / picture.height))
      : Math.min(range.most, Math.max(near, 1.5 * view.scale));
    show(viewAt(picture, scale, most), most, x, y);
  });
  head.querySelector('span')?.after(zoom);
  show(view, opening, 0, 0);
  const take = () => {
    isPlaced = true;
    held();
  };
  bindFrameHandles(panel, head, {
    moved: take,
    grab: () => {
      const start = view,
        { x, y } = corner(),
        from = panel.getBoundingClientRect(),
        most = wholeRoom();
      return (byX, byY) => {
        take();
        show(pulledView(picture, start, byX, byY, most, range), most, x, y, from);
      };
    },
  });
  watchCardZoom(panel, crop, (fromX, fromY) => {
    const start = view,
      { x, y } = corner(),
      from = panel.getBoundingClientRect(),
      { left, top } = crop.getBoundingClientRect(),
      most = wholeRoom();
    // The picture's point under the fingers, which stays under them.
    const heldX = x + (fromX - left) / start.scale,
      heldY = y + (fromY - top) / start.scale;
    return (factor, atX, atY) => {
      take();
      show(zoomedView(picture, start, factor, most, range), most, 0, 0, from);
      // A card that shrinks away from under the pointer would leave the next turn of the wheel to the manuscript.
      const { left: cardLeft, top: cardTop, right, bottom, width, height } = panel.getBoundingClientRect();
      const byX = Math.max(0, atX + CARD_PAD - right),
        byY = Math.max(0, atY + CARD_PAD - bottom);
      if (byX || byY) standAt(panel, { left: cardLeft + byX, top: cardTop + byY, width, height });
      const now = crop.getBoundingClientRect();
      crop.scrollLeft = heldX * view.scale - (atX - now.left);
      crop.scrollTop = heldY * view.scale - (atY - now.top);
    };
  });
}

export { drawCard, openingRoom, readingScale };
