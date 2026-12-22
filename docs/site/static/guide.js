/* The guide's few interactions. Without this script the pages keep their text, pictures and native video controls. */
(() => {
  const korean = document.documentElement.lang === 'ko';
  const words = korean
    ? { pause: '멈춤', play: '재생', again: '다시 보기', copy: '복사', copied: '복사됨' }
    : { pause: 'Pause', play: 'Play', again: 'Watch again', copy: 'Copy', copied: 'Copied' };
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const narrow = matchMedia('(max-width: 640px)');

  /* The film: captions jump to their part, and the picture follows the width and the site's theme. */
  const video = document.querySelector('.film video');
  if (video) {
    const root = document.documentElement;
    const times = JSON.parse(video.dataset.times);
    const steps = [...document.querySelectorAll('.film-steps > li')];
    const toggle = document.createElement('button');
    let kind = '';
    let resume = !still.matches;
    // A browser may refuse to start, and a pause that follows at once cancels the start. The buttons show the state.
    const start = () => video.play().catch(() => {});

    const show = () => {
      const now = video.currentTime;
      const at = times[kind];
      let current = 0;
      at.slice(0, -1).forEach((start, i) => {
        if (now >= start - 0.05) current = i;
      });
      steps.forEach((step, i) => {
        const part = Math.min(1, Math.max(0, (now - at[i]) / (at[i + 1] - at[i])));
        step.style.setProperty('--part', video.paused && !now ? 0 : part);
        if (i === current && (now > 0 || !video.paused)) step.firstElementChild.setAttribute('aria-current', 'step');
        else step.firstElementChild.removeAttribute('aria-current');
      });
      toggle.textContent = video.ended ? words.again : video.paused ? words.play : words.pause;
    };
    const load = () => {
      const next = narrow.matches ? 'phone' : 'desk';
      const name = `${video.dataset.film}film-${next}.${video.dataset.language}.${root.classList.contains('dark') ? 'dark' : 'light'}`;
      if (video.dataset.name === name) return;
      const at = kind === next ? video.currentTime : 0;
      const playing = !video.paused;
      kind = next;
      video.dataset.name = name;
      video.poster = `${name}.jpg`;
      video.src = `${name}.mp4`;
      if (at) video.currentTime = at;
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
        video.currentTime = times[kind][i] + 0.05;
        if (still.matches) video.currentTime = times[kind][i + 1] - 0.1;
        else start();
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
    new MutationObserver(load).observe(root, { attributeFilter: ['class'] });
    new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) video.pause();
        else if (resume && !video.ended) start();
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

  /* A search result opens the symptoms that hold its words. Sphinx marks them 10 ms after the page is ready. */
  addEventListener('load', () => {
    setTimeout(() => {
      for (const mark of document.querySelectorAll('.symptoms .highlighted')) mark.closest('details').open = true;
    }, 20);
  });

  /* A copy button on every command. */
  for (const block of navigator.clipboard ? document.querySelectorAll('.yue div.highlight') : []) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'copy';
    button.textContent = words.copy;
    button.addEventListener('click', async () => {
      await navigator.clipboard.writeText(block.querySelector('pre').textContent.trimEnd());
      button.textContent = words.copied;
      setTimeout(() => (button.textContent = words.copy), 1600);
    });
    block.append(button);
  }
})();
