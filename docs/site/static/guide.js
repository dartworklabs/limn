/* The guide's few interactions. Without this script the pages keep their text, pictures and native video controls. */
(() => {
  const korean = document.documentElement.lang === 'ko';
  const words = korean
    ? { pause: '멈춤', play: '재생', again: '다시 보기', copy: '복사', copied: '복사됨' }
    : { pause: 'Pause', play: 'Play', again: 'Watch again', copy: 'Copy', copied: 'Copied' };
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const narrow = matchMedia('(max-width: 640px) and (orientation: portrait)');

  /* The film: captions jump to their part, and the picture follows the width and the site's theme. */
  const video = document.querySelector('.film video');
  if (video) {
    const root = document.documentElement;
    const times = JSON.parse(video.dataset.times);
    const steps = [...document.querySelectorAll('.film-steps > li')];
    const toggle = document.createElement('button');
    let kind = '';
    // Cleared when the reader pauses, so scrolling back does not start the film again.
    let resume = true;
    // A browser may refuse to start, and a pause that follows at once cancels the start. The buttons show the state.
    const start = () => video.play().catch(() => {});
    // The page loads no film before it plays, so a still picture from the middle has to be asked for.
    const seek = (at) => {
      if (!video.readyState) {
        video.preload = 'auto';
        video.load();
      }
      video.currentTime = at;
    };
    const part = (now, at) => Math.max(0, at.slice(0, -1).findLastIndex((begin) => now >= begin - 0.05));

    const show = () => {
      const now = video.currentTime;
      const at = times[kind];
      const current = part(now, at);
      steps.forEach((step, i) => {
        const done = Math.min(1, Math.max(0, (now - at[i]) / (at[i + 1] - at[i])));
        step.style.setProperty('--part', done);
        if (i === current && (now > 0 || !video.paused)) step.firstElementChild.setAttribute('aria-current', 'step');
        else step.firstElementChild.removeAttribute('aria-current');
      });
      toggle.textContent = video.ended ? words.again : video.paused ? words.play : words.pause;
    };
    const load = () => {
      const next = narrow.matches ? 'phone' : 'desk';
      const name = `${video.dataset.film}film-${next}.${video.dataset.language}.${root.classList.contains('dark') ? 'dark' : 'light'}`;
      if (video.dataset.name === name) return;
      // The two cuts run at their own pace: keep the caption, and how far its part has run.
      let at = video.ended ? 0 : video.currentTime;
      if (at && kind !== next) {
        const [from, to] = [times[kind], times[next]];
        const i = part(at, from);
        at = to[i] + ((at - from[i]) / (from[i + 1] - from[i])) * (to[i + 1] - to[i]);
      }
      const playing = !video.paused;
      kind = next;
      video.dataset.name = name;
      video.poster = `${name}.jpg`;
      video.src = `${name}.mp4`;
      if (at) seek(at);
      if (playing) start();
      video.closest('.film').dataset.kind = kind;
      show();
    };

    steps.forEach((step, i) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.append(...step.childNodes);
      step.append(button);
      button.addEventListener('click', () => {
        seek(still.matches ? times[kind][i + 1] - 0.1 : times[kind][i] + 0.05);
        if (!still.matches) start();
        show();
      });
    });
    toggle.type = 'button';
    toggle.className = 'film-toggle';
    toggle.addEventListener('click', () => {
      resume = video.paused;
      if (video.paused) start();
      else video.pause();
    });
    video.controls = false;
    video.parentElement.append(toggle);
    for (const name of ['timeupdate', 'play', 'pause', 'ended', 'seeked']) video.addEventListener(name, show);
    load();
    narrow.addEventListener('change', load);
    still.addEventListener('change', () => {
      if (still.matches) video.pause();
    });
    new MutationObserver(load).observe(root, { attributeFilter: ['class'] });
    new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) video.pause();
        else if (resume && !still.matches && !video.ended) start();
      },
      { threshold: 0.4 },
    ).observe(video);
  }

  /* One tab per operating system. The reader's own comes first unless the address names another. */
  for (const choice of document.querySelectorAll('.choice')) {
    const panels = [...choice.children];
    const list = document.createElement('div');
    list.setAttribute('role', 'tablist');
    const tabs = panels.map((panel, i) => {
      const tab = document.createElement('button');
      tab.type = 'button';
      tab.id = `system-${i}`;
      tab.textContent = panel.querySelector('h2').firstChild.textContent;
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-controls', panel.id);
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      list.append(tab);
      return tab;
    });
    const select = (chosen) => {
      tabs.forEach((tab, i) => {
        tab.setAttribute('aria-selected', String(i === chosen));
        tab.tabIndex = i === chosen ? 0 : -1;
        panels[i].hidden = i !== chosen;
      });
    };
    const follow = () => {
      const target = document.getElementById(decodeURIComponent(location.hash.slice(1)));
      const named = panels.findIndex((panel) => target && panel.contains(target));
      if (named < 0) return false;
      select(named);
      target.scrollIntoView();
      return true;
    };
    tabs.forEach((tab, i) => tab.addEventListener('click', () => select(i)));
    list.addEventListener('keydown', (event) => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (!step) return;
      const next = (tabs.indexOf(event.target) + step + tabs.length) % tabs.length;
      select(next);
      tabs[next].focus();
    });
    choice.prepend(list);
    select(/linux/i.test(navigator.platform) ? 1 : 0);
    follow();
    addEventListener('hashchange', follow);
  }

  /* The words searched for also travel in each result's link. Sphinx passes them only through localStorage, where the
     first page to open removes them and another search replaces them. On a busy machine Chromium can also give a page
     opened from disk an older value than the one just stored, or none. */
  const stored = 'sphinx_highlight_terms';
  const searched = new URLSearchParams(location.search).get('highlight');
  if (searched) localStorage.setItem(stored, searched);
  const results = document.getElementById('search-results');
  if (results) {
    let terms;
    new MutationObserver(() => {
      for (const link of results.querySelectorAll('li > a')) {
        terms ??= localStorage.getItem(stored); // read once, with the first result: another tab can change them later
        if (terms) link.search = new URLSearchParams({ highlight: terms });
      }
    }).observe(results, { childList: true, subtree: true });
  }

  /* Sphinx has the end of a search in Korean, but no words in it: the line over the results would be empty. */
  if (korean && typeof Documentation !== 'undefined')
    Documentation.TRANSLATIONS['Search finished, found one page matching the search query.'] = [
      '검색을 마쳤습니다. ${resultCount}쪽을 찾았습니다.',
    ];

  /* A search result opens the symptoms and the tab that hold its words. Sphinx marks them 10 ms after the page is ready. */
  addEventListener('load', () => {
    setTimeout(() => {
      for (const mark of document.querySelectorAll('.symptoms .highlighted')) mark.closest('details').open = true;
      const found = [...document.querySelectorAll('.choice .highlighted')].map((mark) => mark.closest('[role=tabpanel]'));
      if (found.length && found.every((panel) => panel.hidden)) document.getElementById(found[0].getAttribute('aria-labelledby')).click();
    }, 20);
  });

  /* A copy button on every command. */
  for (const block of navigator.clipboard ? document.querySelectorAll('.yue div.highlight') : []) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'copy';
    button.textContent = words.copy;
    button.addEventListener('click', async () => {
      const command = block.querySelector('pre');
      try {
        await navigator.clipboard.writeText(command.textContent.trimEnd());
      } catch {
        // The browser refused, so leave the command selected for the reader's own copy key.
        getSelection().selectAllChildren(command);
        return;
      }
      button.textContent = words.copied;
      setTimeout(() => (button.textContent = words.copy), 1600);
    });
    block.append(button);
  }
})();
