/** Bind each rendered reference to the authorized Git side before matching blocks. */
import { at } from '../platform/base.ts';
import { findAll } from '../platform/dom.ts';
import { markHiddenPlain } from '../platform/hidden-chars.ts';
import { translate } from '../platform/i18n.ts';
import { pairFigures } from '../markdown/view-figures.ts';

function bindPictures(
  root: HTMLElement,
  side: RevisionSide | null,
  opposite: RevisionSide | null,
  query: string,
  phase: 'old' | 'new',
) {
  // Only use content keys where the other side also proves the path. Unsupported markup
  // (for example an alt text rewrapped over two lines) says nothing about a byte change.
  const known = new Set(opposite?.images?.filter((ref) => ref.status !== 'asset_unreadable').map((ref) => ref.path));
  let missing = !!side?.images_limited;
  for (const box of findAll(root, '.md-pic', HTMLElement)) {
    const image = box.querySelector('img');
    if (!image) continue;
    const line = Number(
      box.closest('[data-line]')?.getAttribute('data-line') || box.closest('[data-lo]')?.getAttribute('data-lo'),
    );
    const item = side?.images?.find((ref) => ref.line === line && ref.path === box.dataset.path);
    if (item && known.has(item.path) && item.status !== 'asset_unreadable') box.dataset.blob = item.oid || item.status;
    if (item?.status === 'ok' && item.oid && Number.isSafeInteger(item.ref)) {
      image.dataset.revisionSrc = at('/api/revision-asset' + query + '&side=' + phase + '&ref=' + item.ref);
    } else {
      missing = true;
      box.dataset.reason =
        item?.status === 'file_not_found'
          ? translate('이 버전에는 그림 파일이 없습니다.')
          : item?.status === 'asset_too_large'
            ? translate('그림이 8 MiB를 넘습니다.')
            : translate('이 버전의 그림을 확인할 수 없습니다.');
    }
  }
  return missing;
}

// Only the pictures retained by the comparison require bytes. Never ask the working tree as a fallback.
function loadPictures(root: HTMLElement) {
  for (const box of findAll(root, '.md-pic', HTMLElement)) {
    const image = box.querySelector('img');
    if (!image) continue;
    if (image.dataset.revisionSrc) image.src = image.dataset.revisionSrc;
    else {
      box.className = 'md-img';
      box.dataset.tip = box.dataset.reason || '';
      box.textContent = translate('그림') + ': ' + markHiddenPlain(image.alt || box.dataset.path || '');
    }
  }
}
function pairPictures(before: HTMLElement, after: HTMLElement) {
  const pictures = (block: HTMLElement) =>
    findAll(block, '.md-pic', HTMLElement).filter((box) => box.closest('p,li,tr,h1,h2,h3,h4,h5,h6') === block);
  const old = pictures(before);
  pictures(after).forEach((box, index) => {
    const was = old[index];
    if (
      was?.dataset.blob &&
      box.dataset.blob &&
      was.dataset.path === box.dataset.path &&
      was.dataset.blob !== box.dataset.blob
    )
      pairFigures(was, box);
  });
}
export { bindPictures, loadPictures, pairPictures };
