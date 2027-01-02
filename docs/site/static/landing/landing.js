/* The landing page's few interactions. Without this script the manuscript shows every note at once, the film keeps the
   browser's own controls and the commands stay selectable. */
(() => {
  /* The story: the step whose text is nearest the reading line decides what lies on the manuscript. */
  const story = document.querySelector('.story');
  const stage = story.querySelector('.stage');
  const steps = [...story.querySelectorAll('.step')];
  const wide = matchMedia('(min-width: 900px)');
  let waiting = false;
  const settle = () => {
    waiting = false;
    // On a narrow screen the manuscript covers the top, so a step begins once its text comes up from the bottom edge.
    const top = wide.matches ? innerHeight * 0.72 : (stage.getBoundingClientRect().bottom + innerHeight) / 2 + 40;
    story.dataset.step = steps.filter((step) => step.firstElementChild.getBoundingClientRect().top < top).length;
  };
  const ask = () => {
    if (!waiting) requestAnimationFrame(settle);
    waiting = true;
  };
  addEventListener('scroll', ask, { passive: true });
  addEventListener('resize', ask);
  settle();

  /* The film: plays once when it comes into sight, unless the reader prefers stillness or paused it. */
  const video = document.querySelector('.screen video');
  const toggle = document.querySelector('.screen button');
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  if (matchMedia('(max-width: 640px) and (orientation: portrait)').matches) {
    video.poster = video.poster.replace('film-desk', 'film-phone');
    video.src = video.src.replace('film-desk', 'film-phone');
    video.width = 376;
    video.classList.add('phone');
  }
  const label = () => {
    toggle.textContent = video.ended ? toggle.dataset.again : video.paused ? toggle.dataset.play : toggle.dataset.pause;
  };
  // A browser may refuse to start; the button then still says Play.
  const start = () => video.play().catch(() => {});
  let resume = true;
  for (const event of ['play', 'pause', 'ended']) video.addEventListener(event, label);
  toggle.addEventListener('click', () => {
    resume = video.paused;
    if (video.paused) start();
    else video.pause();
  });
  new IntersectionObserver(
    ([entry]) => {
      if (!entry.isIntersecting) video.pause();
      else if (resume && !video.ended && !still.matches) start();
    },
    { threshold: 0.5 },
  ).observe(video);
  video.controls = false;
  toggle.hidden = false;
  label();

  /* The copy button; a browser that refuses leaves the commands selected. */
  const copy = document.querySelector('.copy');
  const command = copy.parentElement.querySelector('code');
  const name = copy.textContent;
  copy.hidden = false;
  copy.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(command.textContent);
      copy.textContent = copy.dataset.done;
      setTimeout(() => (copy.textContent = name), 1600);
    } catch {
      getSelection().selectAllChildren(command);
    }
  });
})();
