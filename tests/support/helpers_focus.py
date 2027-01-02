"""What a test reads of the focus ring on screen: whether it is drawn, in which colour, and whether anything cuts it."""

# The focused element's ring against what clips it: its class, the outline's style, width and colour beside --ring's, the
# ring's box (the border box grown by the outline's width and offset), the row's box, and the box every ancestor that clips
# (overflow other than visible) leaves - each one's padding box, without its scroll bar - with how far the ring and the row
# pass each side of it (0 when inside).
FOCUS_RING = """() => {const e = document.activeElement, cs = getComputedStyle(e), r = e.getBoundingClientRect();
  const probe = document.createElement('i'); probe.style.color = 'var(--ring)'; document.body.append(probe);
  const ring = getComputedStyle(probe).color; probe.remove();
  const g = cs.outlineStyle === 'none' ? 0 : parseFloat(cs.outlineWidth) + parseFloat(cs.outlineOffset);
  const box = {l: r.left - g, t: r.top - g, r: r.right + g, b: r.bottom + g}, row = {l: r.left, t: r.top, r: r.right, b: r.bottom};
  let clip = {l: -1e9, t: -1e9, r: 1e9, b: 1e9};
  for (let p = e.parentElement; p; p = p.parentElement) {const s = getComputedStyle(p);
    if (s.overflowX === 'visible' && s.overflowY === 'visible') continue;
    const q = p.getBoundingClientRect(), l = q.left + p.clientLeft, t = q.top + p.clientTop;
    clip = {l: Math.max(clip.l, l), t: Math.max(clip.t, t), r: Math.min(clip.r, l + p.clientWidth), b: Math.min(clip.b, t + p.clientHeight)};}
  const past = b => [clip.l - b.l, clip.t - b.t, b.r - clip.r, b.b - clip.b].map(v => Math.max(0, Math.round(v * 100) / 100));
  return {cls: e.className, page: e.dataset.page, style: cs.outlineStyle, width: cs.outlineWidth, colour: cs.outlineColor, ring,
    ringPast: past(box), rowPast: past(row)};}"""
