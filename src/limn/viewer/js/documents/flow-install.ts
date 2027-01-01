// A settings check never installs. The one-time approval is kept only in this tab. A viewer reached under a base path has
// none of this (index.html's part without one): several papers then run on one server, which is not one paper's to
// restart.
import { api, writingChanges } from '../platform/api.ts';
import { changesDeferred } from '../platform/notices.ts';
import { $ } from '../platform/dom.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';

let offer: UpdateAnswer | null = null;
let busy = false;
let waiting = false;
let deadline = 0;
let nextStep: HTMLButtonElement | null = null;
const labels = {
  now: '지금 업데이트',
  install: '업데이트 및 재시작',
  refresh: '새로 고침',
  status: '상태 다시 확인',
};

/** The panel's elements, or null in a viewer that has no update of its own. */
function updateParts() {
  const panel = $('#update-panel'),
    check = $('#update-check'),
    version = $('#update-version'),
    text = $('#update-message'),
    cancel = $('#update-cancel'),
    link = $('#update-notes');
  return panel && check && version && text && cancel && link ? { panel, check, version, text, cancel, link } : null;
}
function displayUpdate(message: string, action: keyof typeof labels | '' = '', notes = false) {
  const parts = updateParts();
  if (!parts) return;
  const { panel, check, version, text, cancel, link } = parts;
  panel.hidden = false;
  check.setAttribute('aria-expanded', 'true');
  check.disabled = busy;
  if ($('#more').dataset.group === 'settings') $('#more-content').scrollTop = 0;
  version.textContent = offer?.latest
    ? offer.latest === offer.current || offer.status === 'current'
      ? 'v' + offer.current
      : 'v' + offer.current + ' → v' + offer.latest
    : '';
  text.textContent = message;
  nextStep?.remove();
  nextStep = null;
  if (action && offer?.ticket) {
    nextStep = document.createElement('button');
    nextStep.type = 'button';
    nextStep.className = action === 'status' ? 'btn-secondary' : 'btn-default';
    nextStep.id = 'update-' + action;
    nextStep.dataset.act = nextStep.id;
    nextStep.textContent = translate(labels[action]);
    cancel.after(nextStep);
  }
  cancel.hidden = busy;
  cancel.textContent = translate(action === 'install' ? '취소' : '돌아가기');
  link.hidden = !notes || !offer?.latest;
  if (!link.hidden && offer?.latest)
    link.href = 'https://github.com/dartworklabs/limn/releases/tag/v' + encodeURIComponent(offer.latest);
}

function blockedMessage(answer: UpdateAnswer) {
  if (answer.retry)
    return translateTemplate('지금은 업데이트할 수 없습니다. {seconds}초 후 다시 확인하세요.', {
      seconds: answer.retry,
    });
  if (answer.status === 'expired')
    return translate('승인이 만료됐거나 대상이 바뀌었습니다. 업데이트를 다시 확인하세요.');
  if (answer.status === 'rolled_back') return translate('업데이트에 실패해 이전 버전으로 복구했습니다.');
  if (answer.status === 'busy')
    return translate('다른 사용이나 작업이 있어 설치를 보류했습니다. 잠시 후 다시 확인하세요.');
  if (answer.status === 'disabled') return translate('이 서버에서는 지금 설치할 수 없습니다. 운영자에게 문의하세요.');
  return translate('업데이트에 실패했습니다. 운영자에게 서버 상태를 확인해 주세요.');
}

function showOffer() {
  if (!offer) return;
  if (offer.status === 'available') {
    displayUpdate(
      offer.ticket
        ? translate('새 버전을 설치할 수 있습니다.')
        : translate('새 버전이 있습니다. 설치는 지정된 서버 소유자만 할 수 있습니다.'),
      offer.ticket ? 'now' : '',
      true,
    );
  } else if (offer.status === 'current') {
    displayUpdate(
      translateTemplate('최신 버전입니다. {time} 확인', {
        time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }),
      }),
    );
  } else if (offer.status === 'unavailable') {
    displayUpdate(translate('최신 버전을 확인하지 못했습니다. 잠시 후 다시 시도하세요.'));
  } else displayUpdate(blockedMessage(offer), '', !!offer.latest);
}

async function pollInstall() {
  if (!waiting || !offer) return;
  let message = translate('서버에 다시 연결하고 있습니다…');
  try {
    const result = (await api('GET /api/update/status', { silent: true, wait: 5000 })).data;
    if (result.ticket === offer.ticket && result.version === offer.latest) {
      if (result.status === 'updated') {
        const running = (await api('GET /api/version', { silent: true, wait: 5000 })).data;
        if (running.version === offer.latest) {
          waiting = false;
          busy = false;
          displayUpdate(translate('업데이트가 완료됐습니다. 새로 고침하면 새 버전이 열립니다.'), 'refresh');
          return;
        }
      } else if (result.status === 'preparing' || result.status === 'queued') {
        message = translate(
          result.status === 'queued' ? '업데이트 요청을 접수했습니다.' : '업데이트를 준비하고 있습니다…',
        );
      } else {
        waiting = false;
        busy = false;
        displayUpdate(blockedMessage(result));
        return;
      }
    }
  } catch {
    // A restart interrupts requests. Only repeat the read, never the installation.
  }
  if (Date.now() >= deadline) {
    busy = false;
    displayUpdate(translate('설치 결과를 아직 확인하지 못했습니다.'), 'status');
    return;
  }
  displayUpdate(message);
  window.setTimeout(() => void pollInstall(), 2500);
}

async function updateAction(action: string, draft: () => boolean, reload: () => void) {
  const parts = updateParts();
  if (busy || !parts) return;
  if (action === 'update-cancel') {
    if (nextStep?.id === 'update-install') {
      showOffer();
      nextStep?.focus();
    } else {
      parts.panel.hidden = true;
      parts.check.setAttribute('aria-expanded', 'false');
      parts.check.focus();
    }
    return;
  }
  if (waiting) {
    busy = true;
    deadline = Date.now() + 300000;
    displayUpdate(translate('설치 결과를 확인하고 있습니다…'));
    await pollInstall();
    return;
  }
  if (action === 'update-check') {
    busy = true;
    offer = null;
    displayUpdate(translate('최신 버전을 확인하고 있습니다…'));
    try {
      offer = (await api('POST /api/update/check', { body: {}, silent: true, wait: 45000 })).data;
    } catch {
      offer = { status: 'unavailable' };
    }
    busy = false;
    showOffer();
    if ($('#more').open && $('#more').dataset.group === 'settings') parts.cancel.focus({ preventScroll: true });
    return;
  }
  if (!offer?.ticket || action !== nextStep?.dataset.act) return;
  if (draft() || writingChanges() || changesDeferred()) {
    displayUpdate(
      translate('작성 중인 내용이나 저장 대기 중인 작업이 있습니다. 저장을 마친 뒤 다시 시도하세요.'),
      action === 'update-refresh' ? 'refresh' : 'now',
    );
    return;
  }
  if (action === 'update-refresh') {
    reload();
    return;
  }
  if (action === 'update-now') {
    displayUpdate(
      translateTemplate('이 계정의 서버 {n}대를 재시작합니다. 연결이 잠시 끊기니 먼저 작업을 저장하세요.', {
        n: offer.count,
      }),
      'install',
    );
    parts.cancel.focus();
    return;
  }
  if (action !== 'update-install' || nextStep?.id !== 'update-install') return;
  busy = true;
  waiting = true;
  displayUpdate(translate('업데이트를 요청하고 있습니다…'));
  try {
    const result = (await api('POST /api/update/apply', { body: { ticket: offer.ticket }, silent: true, wait: 30000 }))
      .data;
    if (result.status !== 'queued') {
      busy = false;
      waiting = false;
      displayUpdate(blockedMessage(result));
      return;
    }
    displayUpdate(translate('업데이트 요청을 접수했습니다.'));
  } catch {
    // The server might have accepted the request before losing the connection.
  }
  deadline = Date.now() + 300000;
  window.setTimeout(() => void pollInstall(), 2500);
}

export { updateAction };
