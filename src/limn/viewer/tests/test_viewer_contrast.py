"""Small text reads at 4.5:1 as it is drawn (docs/handbook/viewer.md §토큰 '흐린 글자는 작은 글자다', issue #277).

FrontendColourRoles checks token pairs - a token on the surfaces named in a list. A rule can still put the muted text
on a surface nobody listed, or dim it with an opacity, and pass: the excerpt's context line numbers drew the muted
text at 70% (3.4:1 in light, 4.0:1 under a dark hover) and the light subtle text sat on a hover's --accent at 3.8:1.
This walks the page as Chromium draws it instead. In each state - cards (a suggestion's warning line too), done rows,
the Trash, notices, the outline, the documents bar, its popover and the navigation sheet, the split pane's tab labels,
header and search results, the composer's excerpt,
verdict row and suggestion switch on the manuscript (its editor before and after its first read, a note that may join an
overlapped pin and tags one of two people with one name), the reviewer's PDF and the figure, the page verdict lines, the
changes view's commit list and diffs, an instance with no pins, with a real mouse on rows and keyboard focus - it reads
what the page draws as text: every text node (an SVG text's fill), the generated text of ::before and ::after, a field's
value and its placeholder. It composites each one's colour with the backgrounds and opacities of the elements under it -
and of its own pseudo-element, the placeholder's too - as the browser paints them, and holds small text to 4.5:1 and
large text to 3:1, in the light and the dark theme, on a desktop with a mouse, a phone and an unfolded foldable. A text
inside a disabled control is not held (WCAG 1.4.3 exempts inactive controls). A text drawn in or over what this
compositing cannot paint - a background image or gradient, a mask, a filter or a blend on its pseudo-element or on any
element under it, an SVG gradient fill or any stroke, a colour in a colour space it does not read - is a failure unless
UNPAINTED names every element that carries one and why; and an element UNPAINTED names must carry one under text the
walk reads.

Every style rule that sets text in the muted or subtle colour (directly or through a custom property that leads to
them), or sets an opacity, is either reached by the walk - it set the colour of, or dimmed, text the walk held - or
listed in NOT_WALKED with the reason its text needs no walk. A new such rule fails the walk's test until it is one or
the other.

Run: LIMN_TEST_REQUIRE_BROWSER=1 uv run pytest -q src/limn/viewer/tests/test_viewer_contrast.py
"""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from limn.administration import serve_documents as startup_documents
from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.location import source as pick_source
from limn.platform.tailnet import TailnetDirectory, TailnetUser
from limn.revisions import comparison, execution as revision_execution
from limn.security.access import LOCAL_ACTOR

import helpers_figure
from helpers import add_pin, edit_stored, minimal_pdf, ps
from helpers_access import ALICE, BOB, REPO_NEW, REPO_OLD, actor
from helpers_authority import post_authority
from helpers_browser import VIEWPORTS, BrowserBase, search_shortcut, settle, until
from helpers_csp import add_test_style

# The devices the walk runs on: a desktop with a mouse and a phone run every scene; the unfolded foldable's mid band (its
# own nav bar with the page indicator, a side panel over the page) runs the list.
DEVICES = {
    "desktop": VIEWPORTS["desktop 1440x900"],
    "phone": VIEWPORTS["phone 390x844"],
    "fold": VIEWPORTS["fold inner 841x673"],
    "tablet": VIEWPORTS["tablet 768x1024"],
}
THEMES = ("light", "dark")
# The documents: the LaTeX manuscript, the figure and the reviewer's PDF of helpers_figure, and enough view-only PDFs that
# the desktop's documents bar folds the rest into [+N] and its popover.
EXTRA_DOCS = [
    "sp=보충 자료:sp.pdf",
    "cl=Cover letter:cl.pdf",
    "hl=Highlights:hl.pdf",
    "ga=그래픽 초록:ga.pdf",
    "da=Appendix A data:da.pdf",
    "db=부록 B 유도:db.pdf",
]
# Two people with one name: wherever one of them is named for a choice, the login stands beside the name (.ml).
SAM1 = {"Tailscale-User-Login": "sam1@example.com", "Tailscale-User-Name": "Sam Jung"}
SAM2 = {"Tailscale-User-Login": "sam2@example.com", "Tailscale-User-Name": "Sam Jung"}
WORDS = {"format": "limn-verdicts/1", "verdicts": [{"key": "채택"}, {"key": "보류"}, {"key": "삭제", "confirm": True}]}
OUTLINE = [("Introduction", 1), ("Methods", 1), ("Results", 2)]  # the manuscript PDF's outline: (title, page)
# An outline in which one name is under two groups, put in the page by a script (the filter then says each result's group), and the
# page's own outline put back after.
GROUPED_OUTLINE = """() => {window.keptOutline = OUTLINE_ENTRIES;
  OUTLINE_ENTRIES = [{title: 'Group A', page: 1, depth: 0, up: -1, frac: 0, number: ''}, {title: 'Results', page: 1, depth: 1, up: 0, frac: 0.2, number: ''},
    {title: 'Group B', page: 2, depth: 0, up: -1, frac: 0, number: ''}, {title: 'Results', page: 2, depth: 1, up: 2, frac: 0.2, number: ''}];
  renderOutline();}"""
# The changes of a HWP or Word document, drawn by the viewer's own code in the changes view of the document that is open: the
# sentence of a change of the file mode, an edit between two neighbours, one put in, and empty ones taken out. No
# document of the walk is of these kinds, whose pages need Docker.
PARAGRAPH_CHANGES = r"""() => {const box = document.querySelector('#revision-diff');
  const patch = ['diff --git a/a.docx b/a.docx', 'old mode 100644', 'new mode 100755', '--- a/a.docx', '+++ b/a.docx',
    '@@ -1,5 +1,4 @@', ' The heading above', '-The words before the edit', '+The words after the edit', '+A paragraph put in',
    '-', '-', ' The paragraph below', ''];
  box.classList.add('pd');
  setHtml(box, renderParagraphDiff(patch.join('\n'), {neighbours: true, pin: {lo: 2, hi: 2}, reachable: true}));}"""
OWN_OUTLINE = "() => {OUTLINE_ENTRIES = window.keptOutline; renderOutline();}"


def outline_pdf(entries, pages=2):
    """A PDF.js-readable PDF of `pages` letter pages, each with one Helvetica line, and a top-level outline of entries
    (ASCII title, 1-based page), each pointing at the top of its page."""
    root = 4 + 2 * pages  # objects: catalog, pages, font, then each page and its content, then the outline
    kids = " ".join("%d 0 R" % (4 + 2 * i) for i in range(pages))
    objs = [
        "<< /Type /Catalog /Pages 2 0 R /Outlines %d 0 R >>" % root,
        "<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, pages),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i in range(pages):
        body = "BT /F1 24 Tf 72 700 Td (Page %d) Tj ET" % (i + 1)
        objs.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R"
            " /Resources << /Font << /F1 3 0 R >> >> >>" % (5 + 2 * i)
        )
        objs.append("<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body))
    m = len(entries)
    objs.append("<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>" % (root + 1, root + m, m))
    for i, (title, at) in enumerate(entries):
        links = "".join(" /%s %d 0 R" % (k, root + 1 + j) for k, j in (("Prev", i - 1), ("Next", i + 1)) if 0 <= j < m)
        objs.append(
            "<< /Title (%s) /Parent %d 0 R%s /Dest [%d 0 R /XYZ 72 740 0] >>" % (title, root, links, 4 + 2 * (at - 1))
        )
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o.encode("ascii") + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    return bytes(out)


# PRELUDE: the page's style rules that set a colour or an opacity, as {key, sel, conds, color, opacity, dims}: a rule is
# keyed by its selector after the @media and @supports conditions it sits in, and it dims text (dims) when it sets an
# opacity or its colour leads to the muted or subtle token - directly, or through custom properties defined anywhere on
# the page whose values lead there. resolveAt(e, value) resolves a colour value as it resolves on element e: its custom
# properties as e computes them. Shared by READ and PAIRS, with the colour helpers they use.
PRELUDE = r"""
  const rules = [], defs = [];
  const visit = (list, conds) => { for (const r of list) {
    if (r instanceof CSSMediaRule) visit(r.cssRules, conds.concat('@media ' + r.conditionText));
    else if (r instanceof CSSSupportsRule) visit(r.cssRules, conds.concat('@supports ' + r.conditionText));
    else if (r instanceof CSSStyleRule) { const color = r.style.getPropertyValue('color').trim(), opacity = r.style.getPropertyValue('opacity').trim();
      for (const p of r.style) if (p.startsWith('--')) defs.push([p, r.style.getPropertyValue(p)]);
      if (color || opacity) rules.push({key: conds.concat(r.selectorText).join(' '), sel: r.selectorText, conds, color, opacity}); } } };
  for (const s of [...document.styleSheets, ...document.adoptedStyleSheets]) visit(s.cssRules, []);   // a test's overrides are adopted sheets
  const refs = v => [...String(v).matchAll(/var\(\s*(--[\w-]+)/g)].map(m => m[1]);
  const dim = new Set(['--muted-foreground', '--subtle-foreground']);
  for (let grew = true; grew;) { grew = false;
    for (const [name, value] of defs) if (!dim.has(name) && refs(value).some(n => dim.has(n))) { dim.add(name); grew = true; } }
  for (const r of rules) r.dims = r.opacity !== '' || refs(r.color).some(n => dim.has(n));
  const rgba = s => { let m = /^rgba?\(([^)]+)\)/.exec(s || '');
    if (m) { const p = m[1].split(/[\s,\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; }
    m = /^color\(srgb ([^)]+)\)/.exec(s || '');
    if (m) { const p = m[1].split(/[\s\/]+/).filter(Boolean).map(Number); return [p[0] * 255, p[1] * 255, p[2] * 255, p.length > 3 ? p[3] : 1]; }
    return null; };
  const probe = document.createElement('i'); probe.style.display = 'none'; document.body.append(probe);
  const resolve = v => { probe.style.color = ''; probe.style.color = v; return probe.style.color ? getComputedStyle(probe).color : null; };
  const resolveAt = (e, v) => { let s = String(v);
    for (let k = 0; k < 20 && /var\(/.test(s); k++)
      s = s.replace(/var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*))?\)/g, (_, n, f) => getComputedStyle(e).getPropertyValue(n).trim() || f || 'transparent');
    return resolve(s); };
  const pm = c => [c[0] * c[3], c[1] * c[3], c[2] * c[3], c[3]], over = (a, b) => [0, 1, 2, 3].map(k => a[k] + b[k] * (1 - a[3]));
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
"""

# READ([root, unpainted]): what the page draws as text under root (default the body), as drawn. For every text node with a
# box (an SVG text by its fill), every ::before and ::after whose content is text, every text field's value and every empty
# field's placeholder - outside .sr-only and a disabled control, not hidden and not fully transparent: its colour and
# the colour beside it as painted - each ancestor's background stacked from the page up, a pseudo-element's own background
# on top, every element's opacity fading its own paint and all inside it as a group, as the browser composites them -
# their WCAG ratio and the ratio it needs (4.5, or 3 for large text: 24px, or 18.66px at weight 700). A text with a
# background image, a gradient, a mask, a filter, a blend or a background colour rgba() cannot read on its pseudo-element
# or an element under it, or drawn in a paint rgba() cannot read (an SVG gradient fill), is not composited: each such
# element that matches no selector of unpainted comes back in `blind`, and the selectors that matched one in `excused`.
# With them, the keys of the dimming rules (PRELUDE) and of those this text used: among the rules setting the colour of
# the pseudo-element (::before, ::after, ::placeholder) or else of the nearest element that has one, those whose colour,
# resolved there, is the one drawn; and every rule setting an opacity under 1 on what is under the text.
READ = (
    "([root, unpainted]) => {"
    + PRELUDE
    + r"""
  root = root || document.body;
  const css = new Map(), style = (e, p) => { const k = p ? p : ''; let m = css.get(e); if (!m) css.set(e, m = {});
    return m[k] || (m[k] = getComputedStyle(e, p || null)); };
  const live = r => r.conds.every(c => c.startsWith('@media ') ? matchMedia(c.slice(7)).matches : CSS.supports(c.slice(10)));
  const hits = (e, sel) => { try { return e.matches(sel); } catch (x) { return false; } };
  // whether sel (a selector list) selects e's pseudo-element p ('::before', '::after', '::placeholder')
  const parts = sel => { const out = []; let d = 0, s = '';
    for (const ch of sel) { if (ch === '(') d++; if (ch === ')') d--; if (ch === ',' && !d) { out.push(s.trim()); s = ''; } else s += ch; }
    return out.concat(s.trim()); };
  const hitsPseudo = (e, sel, p) => parts(sel).some(x => { const k = x.replace(/:?(:before|:after|:placeholder)$/, m => m.replace(/^::?/, '::'));
    return k.endsWith(p) && hits(e, k.slice(0, -p.length) || '*'); });
  // What a computed style c (an element's or a pseudo-element's) paints that this compositing cannot, or '': a background
  // image (a gradient too), a mask, a filter, a blend, or a background colour rgba() cannot read (another colour space).
  const flat = c => c.backgroundImage !== 'none' ? 'background-image'
    : (c.maskImage && c.maskImage !== 'none') || (c.webkitMaskImage && c.webkitMaskImage !== 'none') ? 'mask'
    : c.filter !== 'none' ? 'filter' : c.mixBlendMode !== 'normal' ? 'mix-blend-mode'
    : rgba(c.backgroundColor) ? '' : 'background-color ' + (c.backgroundColor || '(none)');
  // Whether e matches a selector of unpainted; the selectors that excused anything come back in `excused`.
  const excusedBy = new Set(), excused = e => { const s = unpainted.find(x => hits(e, x)); if (s) excusedBy.add(s); return !!s; };
  // The paint an SVG text is drawn with: its fill alone, or null with neither a fill nor a stroke. A stroke - with a fill or
  // without - draws outlines this compositing cannot paint, so the paint is then named with it, which rgba() does not read.
  const svgInk = c => c.stroke === 'none' ? (c.fill === 'none' ? null : c.fill)
    : (c.fill === 'none' ? '' : 'fill ' + c.fill + ' and ') + 'stroke ' + c.stroke;
  // One pixel under the text (text: its colour) or beside it (text: null): a pseudo-element's background and the text in
  // it, then each element paints its background under what is inside it, and its opacity fades the lot; the canvas is white.
  const paint = (chain, text, pseudo) => { let g = null;
    if (pseudo) { const own = pm(rgba(pseudo.backgroundColor) || [0, 0, 0, 0]); g = (text ? over(pm(text), own) : own).map(v => v * Number(pseudo.opacity)); }
    chain.forEach((e, i) => { const own = pm(rgba(style(e).backgroundColor) || [0, 0, 0, 0]), o = Number(style(e).opacity);
      g = (g === null ? (text ? over(pm(text), own) : own) : over(g, own)).map(v => v * o); });
    return over(g, [255, 255, 255, 1]); };
  const hex = c => '#' + c.slice(0, 3).map(v => Math.round(v).toString(16).padStart(2, '0')).join('');
  const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].slice(0, 3).map(c => '.' + c).join('');
  const where = e => { const out = [name(e)]; for (let p = e.parentElement; p && out.length < 4 && !/#/.test(out[0]); p = p.parentElement)
    if (p.id || p.classList.length) out.unshift(name(p)); return out.join(' > '); };
  const shown = e => e.getClientRects().length > 0 && style(e).visibility === 'visible';
  const texts = [], blind = [], used = new Set();
  // read(el, words, p, ink): one drawn text in element el (in its pseudo-element p - '::before', '::after' or '::placeholder' -
  // or '' for el's own text), drawn in ink: a computed colour, or a paint this compositing cannot read (an SVG gradient fill,
  // a colour in another colour space); null draws nothing.
  const read = (el, words, p, ink) => {
    if (!ink || el.closest('.sr-only,:disabled,[aria-disabled=true]')) return;
    const chain = []; for (let e = el; e; e = e.parentElement) chain.push(e);
    const ps = p ? style(el, p) : null, colour = rgba(ink);
    if ((colour ? colour[3] : 1) * (ps ? Number(ps.opacity) : 1) * chain.reduce((o, e) => o * Number(style(e).opacity), 1) === 0) return;
    const at = where(el) + (p || '');
    // Everything about this text the compositing cannot paint - its ink when that is no colour, its pseudo-element's paint and
    // each element's under it - leaves it uncomposited, and each is a blind spot unless the element carrying it (el for the
    // ink and the pseudo-element) matches a selector of unpainted. Every one is asked, not only the nearest.
    const odd = (colour ? [] : [[el, 'drawn in ' + ink]]).concat(ps && flat(ps) ? [[el, 'over ' + p + ' ' + flat(ps)]] : [],
      chain.filter(e => flat(style(e))).map(e => [e, 'over ' + flat(style(e))]));
    if (odd.length) { for (const [e, what] of odd) if (!excused(e)) blind.push(at + " '" + words + "' " + what + ' on ' + where(e)); return; }
    const cs = ps || style(el);
    const fg = paint(chain, colour, ps), bg = paint(chain, null, ps);
    const size = parseFloat(cs.fontSize), large = size >= 24 || (size >= 18.66 && Number(cs.fontWeight) >= 700);
    texts.push({text: words, where: at, ratio: ratio(fg, bg), need: large ? 3 : 4.5, fg: hex(fg), bg: hex(bg)});
    const drawn = (p ? style(el, p) : style(el)).color;
    let mine = p ? rules.filter(r => r.color && r.color !== 'inherit' && live(r) && hitsPseudo(el, r.sel, p)) : [];
    if (mine.length) mine.filter(r => r.dims && resolveAt(el, r.color) === drawn).forEach(r => used.add(r.key));
    else for (const e of chain) { const own = rules.filter(r => r.color && r.color !== 'inherit' && live(r) && hits(e, r.sel));
      if (!own.length) continue; own.filter(r => r.dims && resolveAt(e, r.color) === style(e).color).forEach(r => used.add(r.key)); break; }
    if (p) rules.filter(r => r.opacity && live(r) && hitsPseudo(el, r.sel, p) && Number(r.opacity) < 1).forEach(r => used.add(r.key));
    for (const e of chain) if (Number(style(e).opacity) < 1)
      rules.filter(r => r.opacity && live(r) && hits(e, r.sel)).forEach(r => used.add(r.key));
  };
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let t; (t = walker.nextNode());) {
    const words = t.textContent.replace(/\s+/g, ' ').trim(), el = t.parentElement;
    if (!words || !el || el.closest('script,style,template,textarea,title')) continue;
    const range = document.createRange(); range.selectNodeContents(t);
    if (![...range.getClientRects()].some(b => b.width >= 1 && b.height >= 1) || style(el).visibility !== 'visible') continue;
    read(el, words.slice(0, 40), '', el instanceof SVGElement ? svgInk(style(el)) : style(el).color);
  }
  for (const el of [root, ...root.querySelectorAll('*')]) {
    if (!shown(el)) continue;
    for (const p of ['::before', '::after']) { const c = style(el, p), words = String(c.content).replace(/"([^"]*)"/g, '$1');
      if (c.content === 'none' || c.content === 'normal' || /url\(/.test(c.content) || !words.trim() || c.display === 'none' || c.visibility !== 'visible') continue;
      read(el, words.trim().slice(0, 40), p, c.color); }
    if (el.matches('textarea,input:not([type]),input[type=text],input[type=search],input[type=email],input[type=url],input[type=number],input[type=tel],input[type=password]')) {
      if (el.value.trim()) read(el, el.value.trim().slice(0, 40), '', style(el).color);
      else if (el.placeholder.trim()) read(el, el.placeholder.trim().slice(0, 40), '::placeholder', style(el, '::placeholder').color); }
  }
  probe.remove();
  return {texts, blind, used: [...used], rules: [...new Set(rules.filter(r => r.dims).map(r => r.key))], excused: [...excusedBy]};
}"""
)

# LOOK([root, unpainted]): READ of the first element the selector root matches (the body without one), as {theme: the
# theme it was read in, out: READ's answer, or null when root matches nothing} - one round trip a reading.
LOOK = (
    "([sel, unpainted]) => {const root = sel ? document.querySelector(sel) : null;"
    " return {theme: document.documentElement.dataset.theme, out: sel && !root ? null : ("
    + READ
    + ")([root, unpainted])};}"
)

# PAIRS([[key, need]], surfaces): for each dimming rule named, its colour - faded by the opacity of every rule with its
# selector - drawn on each surface token: the lowest ratio under need, as "key: ratio on --surface"; a rule the page lacks
# or one without a colour is reported as such.
PAIRS = (
    "([named, surfaces]) => {"
    + PRELUDE
    + r"""
  const out = [];
  for (const [key, need] of named) { const r = rules.find(x => x.key === key);
    if (!r || !r.color) { out.push(key + ': no colour rule'); continue; }
    const fg = rgba(resolve(r.color)), fade = rules.filter(x => x.sel === r.sel && x.opacity).reduce((o, x) => o * Number(x.opacity), 1);
    fg[3] *= fade;
    for (const s of surfaces) { const bg = rgba(resolve('var(' + s + ')')), x = ratio(over(pm(fg), pm(bg)), bg);
      if (x < need) out.push(key + ': ' + x.toFixed(2) + ' on ' + s); } }
  probe.remove();
  return out;
}"""
)

# SWITCH(theme): set the theme and finish at once the CSS transitions the switch starts (the controls fade their colours
# over 120ms): their end is the colour the page then draws, which a wait for them to run out would read as well. A card
# the list skips (content-visibility, far from its view) has no style computed, so the switch starts no transition in it;
# reading its colours computes its style then, and that starts the fade from the colour it had - the walk read a skipped
# review card's [확인] mid-fade (an oklab mix, a grey between the themes). So every element's style is computed first.
SWITCH = """t => {const before = new Set(document.getAnimations()); setTheme(t);
  for (const e of document.querySelectorAll('*')) getComputedStyle(e).color;
  for (const a of document.getAnimations()) if (a instanceof CSSTransition && !before.has(a)) a.finish();}"""
# SETTLED_STYLE: the same for the theme the page is in before the first read - a skipped card drawn before the page took
# its theme (boot sets it after the first list) fades in the same way when the walk computes its style.
SETTLED_STYLE = """() => {const before = new Set(document.getAnimations());
  for (const e of document.querySelectorAll('*')) getComputedStyle(e).color;
  for (const a of document.getAnimations()) if (a instanceof CSSTransition && !before.has(a)) a.finish();}"""

# The plain surfaces secondary text sits on: the panes, the badge and track fills, and a hover's or a current row's --accent.
SURFACES = (
    "--background",
    "--sidebar",
    "--card",
    "--popover",
    "--field",
    "--code",
    "--muted",
    "--secondary",
    "--accent",
)
# The Markdown document scene_markdown draws: the muted head line of its front matter (ADR-0032), the muted text of a
# quote, a raw HTML block's placeholder, an inline tag and an image's stand-in, an inert link, and two raw HTML blocks in a
# row as one closed run (its button's muted line).
# Seeds this browser's queue of kept pins through the shipped functions, each record merged over a whole one.
QUEUE_SEED = """async recs=>{for(const r of recs){const rec=Object.assign({v:1,label:'Demo',doc:DEFAULT_DOC,
  build:META.pages_build,pt:{w:612,h:792},rect:null,quote:'q',note:'n',kind_req:'fix',assignee:'agent',mentions:[],
  at:new Date().toISOString(),held:false,why:'',sent:false,place:null,lines:null,idem:offlineKey()},r); await offAdd(rec);} await offlineSync(); return OFF.n;}"""

MD_NOTES = """---
title: 노트
---

# 노트

> 인용한 문장이다.

<div align="center"><b>머리</b></div>

글 사이의 <span>인라인 태그</span>와 ![그림 설명](https://example.org/x.png), [열지 않는 링크](docs/x.md).

<p align="center">하나</p>

<p align="center">둘</p>
"""

# What an excused rule is held to: its text at 4.5:1 (TEXT) or its icon at 3:1 (ICON) on every one of SURFACES in both
# themes, faded by its selector's opacity; or nothing (INACTIVE: a disabled or waiting control, which WCAG 1.4.3 exempts,
# or a drag's passing fade). This is a supplement for what the walk cannot draw: it knows no ancestor's opacity and no
# state's background.
TEXT, ICON, INACTIVE = 4.5, 3.0, None

# The dimming rules the walk does not reach, keyed as READ keys them: what each is held to instead, and why the walk does
# not reach it. A rule here that the walk reaches, or that the page lacks, fails the walk's test, so the list stays true.
NOT_WALKED: dict[str, tuple[float | None, str]] = {
    ".ref-head::before": (ICON, "the reference preview's move handle draws dots without text"),
    ".ref-resize": (ICON, "the reference preview's corner draws diagonal resize strokes without text"),
    ".outline-edge .outline-close": (ICON, "the outline handle paints a chevron with no text"),
    ".panel-reopen": (ICON, "the collapsed panel's edge shows a chevron with no text"),
    "#grip > svg": (ICON, "the pin panel handle paints a chevron with no text"),
    ".md .md-diagram-tools, .md .md-diagram-error": (TEXT, "the notes fixture contains no Mermaid block"),
    ".md-caption, .md-versions, .md-inspect-tools": (TEXT, "the walk does not open the image comparison"),
    '@media (hover: hover) .md .md-pic:not(.md-version > *):not(:where(:not(:disabled, [aria-disabled="true"])):hover, :focus-within) > .md-enlarge': (
        INACTIVE,
        "the magnifier is hidden until its picture has hover or focus",
    ),
    # icons: non-text, 3:1
    "#more .more-grid button > .ic:last-child:not(:first-child)": (ICON, "[도구 및 설정] rows' trailing chevron"),
    "#nav-toc-toggle": (ICON, "the outline toggle, an icon button"),
    "#sel-pop .sp-head > button": (ICON, "the selection popover's cancel button"),
    "#search-box button": (ICON, "search's previous, next and close, icon buttons"),
    "#search-field .ic": (ICON, "the search field's magnifier"),
    "#find-field .ic": (ICON, "the pin list's find field's magnifier"),
    "#search-open": (ICON, "the folded search field's magnifier button"),
    "#status button.nt-x": (ICON, "a status line message's [x]"),
    ".nt-acts button.nt-x": (ICON, "a message's [x]"),
    ".acc-fix-ic": (ICON, "the lock before a fixed row of the access transition: an icon beside the row's words"),
    ".av.agent": (ICON, "an agent's avatar, a bot icon on --accent"),
    ".pin .card-meta .as-chip .ic": (ICON, "the pressable assignee's pencil"),
    ".qmark button.qmark-jump": (ICON, "a kept pin's badge on the page: a clock in an icon button"),
    '.pin-walk button[aria-disabled="true"]': (ICON, "the end of a pin list, a disabled arrow"),
    ".order-pick .ic": (ICON, "the list order's chevron"),
    ".sec-tg > .ic": (ICON, "a section head's chevron"),
    "body.lay-narrow #bar1 #btn-pos .ic": (ICON, "the phone tool bar's location icon"),
    "body.doc-header #bar1 #btn-more": (ICON, "the desktop tool bar's [보기 도구], an icon button"),
    # text: held to 4.5:1 on the surfaces
    "#nav-papers": (TEXT, "the way back to the papers stands only under a base path: the walk opens none"),
    "#crumb-papers + .ic": (ICON, "the mark between the papers and the paper's name, under a base path alone"),
    ".md-wait, .md-note": (
        TEXT,
        "the Markdown surface's line while its source is read, and its notice past the byte or line limit",
    ),
    "#revision-other .rd-meta, #revision-diff .rd-meta": (
        TEXT,
        "a diff's remark (a binary file, a missing last newline): the walk's commits have none",
    ),
    ".order-pick > select": (INACTIVE, "the platform's order menu lies unseen over its name, which the walk reads"),
    ".cc": (
        TEXT,
        "a hidden character's name box (platform/hidden-chars.ts): no text the walk opens holds such a character",
    ),
    ".md.tx .ln::before": (TEXT, "a text document's line numbers: the walk opens no text document"),
    ".md .tx-note": (
        TEXT,
        "the notices above a text or Markdown document's lines: the walk opens neither surface's notices",
    ),
    ".mdc-legend": (
        TEXT,
        "the rendered compare's legend (revisions/view-rendered-compare.ts): the walk opens no Markdown changes view",
    ),
    ".mdc-info": (TEXT, "the rendered compare's notes above it: the walk opens no Markdown changes view"),
    ".mdc-doc .mdc-ghost": (
        TEXT,
        "a moved block's old place in the rendered compare: the walk opens no Markdown changes view",
    ),
    # inactive or passing: not held
    "button:disabled": (INACTIVE, "a disabled control"),
    '#btn-rebuild[aria-disabled="true"]': (INACTIVE, "[PDF 재빌드], an icon button, while its build runs"),
    ".review-route button:disabled": (INACTIVE, "the previous or next arrow at the end of the review route"),
    '.vd-btns button[aria-disabled="true"]': (INACTIVE, "a verdict button that cannot be pressed"),
    'body.role-viewer button.pair-switch[aria-disabled="true"]': (
        INACTIVE,
        "the viewer role's pair link switch, which it can never press",
    ),
    "#composer:has(#c-body.busy) #c-verdict-row button": (INACTIVE, "the verdict buttons while their save is out"),
    ".busy": (INACTIVE, "a control waiting for the server's answer"),
    '.nt-act[aria-busy="true"]': (INACTIVE, "a message's action while its request is out"),
    "#m-rebuild .m-tail": (
        INACTIVE,
        "[도구 및 설정]'s '빌드 중', shown only while its button is disabled by a running build",
    ),
    "body.side-snap-collapse :is(#bar2, #build-err, #banner, #composer, #list, #c-actions)": (
        INACTIVE,
        "the panel fading while a drag is about to collapse it",
    ),
    ".mark.moving": (
        INACTIVE,
        "the mark of the pin whose badge is under the hand, standing back while that drag runs",
    ),
    # a colour no drawn text takes: a container's default that each part inside sets for itself, or a field's colour while
    # it is empty
    ":is(#outline-items, #ns-outline-items) .ol-more": (
        TEXT,
        "the outline's note on entries it did not read: shown only for an outline over the cap, which the walk's has none of",
    ),
    "#section-strip": (TEXT, "the section strip's default: its section and page set their own colours"),
    ".msg.ev": (
        TEXT,
        "a state record's default: its head and its note set their own colours (the review's close has one)",
    ),
    ".sg-text[readonly]": (
        TEXT,
        "the suggestion editor before its first fill, read-only and empty: the walk reads its placeholder (textarea's)",
    ),
    # text in a state the walk's fixture does not reach
    "#doc-select-wrap label": (TEXT, "the documents select's label: no rule shows #doc-select-wrap in any band"),
    "#more .m-l small": (TEXT, "[도구 및 설정]'s '지금 밝게' under the system theme: the walk sets the theme"),
    "#revision-more": (TEXT, "the commit list's [더 보기]: needs more commits than one page of the list"),
    ".ov-no": (TEXT, "the figure overlay's page number: needs a figure with two builds in the changes view"),
    ".ov-none": (TEXT, "the figure overlay's missing page: needs a figure with two builds in the changes view"),
    ".pv button.pv-note .ic-pencil": (
        ICON,
        "an editable saved reason's pencil on a page line: the walk saves no reason",
    ),
    ".pv .pv-busy": (
        TEXT,
        "a page line's '보류 저장 중…': shown only while its save is out, which the walk does not hold",
    ),
    ".pv .pv-pop-f": (TEXT, "the reason popover's row: open only after a page-line save, which the walk does not make"),
    ".pv .pv-pop-from": (TEXT, "the reason popover's '#15 채택에서 옮김': only after a draft moved to a new verdict"),
    "#doc #pv-panel .pv-fig-t": (
        TEXT,
        "the verdict panel's figure title: the walk's panel is the view-only PDF's, whose pages have no title; the figure"
        " panel's title is held at 4.5:1 in both themes by test_viewer_verdict_panel",
    ),
}

# The elements that may carry what READ cannot composite (a background image, a gradient, a mask, a filter, a blend, a
# colour it cannot read) under or in text, as selectors, and why the text there needs no compositing. Each must carry one
# under text the walk reads, so the list stays true.
UNPAINTED: dict[str, str] = {}  # none today: the walk found no text over one


def fake_compile(spec, jobdir, timeout):
    """A comparison build that writes a one-page PDF instead of running latexdiff and latexmk."""
    (jobdir / "revision.pdf").write_bytes(minimal_pdf("diff"))
    return comparison.ComparisonBuilt([])


def put_cases(page, cases: str) -> None:
    """Put a fixture's <style>...</style><markup> on the page: the style as a constructed stylesheet (helpers_csp
    add_test_style - the page's policy refuses an inline <style>), the markup at the end of the body."""
    css, _, markup = cases.partition("</style>")
    add_test_style(page, css.replace("<style>", "", 1))
    page.evaluate("h=>document.body.insertAdjacentHTML('beforeend',h)", markup)


class ContrastWalk(BrowserBase):
    """A Git manuscript of three commits by two authors, served with the figure document, the reviewer's PDF and six
    more view-only PDFs; the manuscript's build carries a PDF with an outline, and the manuscript and the reviewer's PDF
    have verdict words (the PDF's on its pages). The pins draw every list row: an open request assigned to Bob with a
    thread, an open question, a pin an agent closed (awaiting review) whose range is a changed line and the unchanged
    line above it, a done pin and a dropped one, and two suggested edits - one folded past five rows, one whose lines
    changed since. Two more people share the name Sam Jung. Holds the walk's scenes, none of its tests; the comparison
    build is faked, and the figure's and the PDF's picks go to the real handler."""

    WHO = ALICE
    maxDiff = None  # every short text in the report, not the first
    # While no_pins, the pin lists answer as an instance without pins does; while unread, reading a range's exact lines for
    # a suggestion fails as for a range outside its file.
    no_pins = unread = False

    def setUp(self):
        """Serve the documents, commit the manuscript three times, seed the pins, and fake the comparison build."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        src = ps.APP.C.src
        self.main.write_text(REPO_OLD, encoding="utf-8")
        self.docs = self.serve_documents(src)
        for name, page in (("main", False), ("reviewer", True)):
            (src / ("%s.limnverdicts.json" % name)).write_text(json.dumps({**WORDS, "page": page}), encoding="utf-8")
        patch = mock.patch.object(pick_source, "region_text", return_value="")
        patch.start()
        self.addCleanup(patch.stop)
        A, B = actor(ALICE), actor(BOB)
        for person in (A, B, actor(SAM1), actor(SAM2)):
            ps.APP.people_directory.record(person)
        self.repo = self.main.parent.parent
        self.git("init", "--quiet")
        self.commit(REPO_OLD, "Bob Park", "첫 원고")
        store = ps.APP.pin_lifecycle.context
        self.thread = add_pin(
            {
                "file": str(self.main),
                "lo": 6,
                "hi": 7,
                "page": 1,
                "note": "이 문단을 줄여 주세요",
                "assignee": BOB["Tailscale-User-Login"],
            },
            A,
        ).record["id"]
        add_pin(
            {"file": str(self.main), "lo": 13, "hi": 13, "page": 1, "note": "근거가 있나요?", "kind_req": "question"}, B
        )
        self.review = add_pin(
            {
                "file": str(self.main),
                "lo": 3,
                "hi": 4,
                "page": 1,
                "note": "첫 문장 보강",
                "frac": [0.15, 0.22, 0.65, 0.045],
            },
            A,
        ).record["id"]
        done = add_pin({"file": str(self.main), "lo": 9, "hi": 9, "page": 1, "note": "오타"}, A).record["id"]
        gone = add_pin({"file": str(self.main), "lo": 10, "hi": 10, "page": 1, "note": "지울 핀"}, A).record["id"]
        fix = self.commit(REPO_NEW, "Alice Kim", "첫 문단 보강")
        # A suggestion on two lines the next commit rewords one of: 'changed', so its card says over its diff, in the
        # warning colour, that the agent will not apply it.
        self.warned = add_pin(
            {
                "file": str(self.main),
                "lo": 15,
                "hi": 16,
                "page": 1,
                "note": "줄여 씁니다",
                "suggest": {"base": "Filler six.\nFiller seven.", "text": "Filler six and seven."},
            },
            A,
        ).record["id"]
        self.commit(
            REPO_NEW.replace("Filler two.", "Filler two, reworded.").replace(
                "Filler seven.", "Filler seven, reworded."
            ),
            "Bob Park",
            "채움 문장 다듬기",
        )
        ps.APP.pin_lifecycle.close_pin(
            self.review,
            post_authority(store().store, dict(LOCAL_ACTOR), "close", self.review),
            CloseRequest(reply="한 문장을 더했습니다", ref=fix[:8]),
        )
        ps.APP.pin_lifecycle.close_pin(
            done, post_authority(store().store, A, "close", done), CloseRequest(reply="고쳤습니다")
        )
        # A second pin an agent closed saying nothing: the review section can pick (two listed pins), and this pin's result
        # row has no result - its box is disabled and its line says to confirm it from its card.
        self.review_bare = add_pin(
            {"file": str(self.main), "lo": 12, "hi": 12, "page": 1, "note": "그림 번호"}, A
        ).record["id"]
        ps.APP.pin_lifecycle.close_pin(
            self.review_bare,
            post_authority(store().store, dict(LOCAL_ACTOR), "close", self.review_bare),
            CloseRequest(),
        )
        for who, text in (
            (B, "어느 문장을 뺄까요?"),
            (A, "#%d 와 같은 문제입니다" % gone),
            (B, "둘째 문장을 뺍니다. " * 30),
            (A, "좋습니다"),
        ):  # four entries: the oldest folds under [이전 1건 보기], a long one under [더 보기], a reference to a deleted pin
            ps.APP.pin_lifecycle.reply_pin(self.thread, text, post_authority(store().store, who, "reply", self.thread))
        ps.APP.pin_trash.drop_pin(gone, post_authority(ps.APP.pin_trash.context().store, A, "drop", gone))
        lines = self.main.read_text(encoding="utf-8").splitlines()
        at = (
            lines.index("Filler three.") + 1
        )  # a suggested edit of nine lines for one: its diff folds, with [제안 펼치기]
        suggest = {"base": lines[at - 1], "text": "\n".join("Filler three, part %d." % i for i in range(9))}
        self.suggested = add_pin(
            {"file": str(self.main), "lo": at, "hi": at, "page": 1, "note": "나눠 씁니다", "suggest": suggest}, A
        ).record["id"]
        old = time.time() - 3600  # the sources an hour older than the builds: the builds are current
        for path in src.rglob("*"):
            if ".git" not in path.parts:
                os.utime(path, (old, old))
        # The pins are counted in the source as it now is: a pin of a later version is not compared with a selection.
        edit_stored(lambda pins: [pin.update(synced_at=old) for pin in pins])
        patcher = mock.patch.object(revision_execution, "revision_compile", side_effect=fake_compile)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def serve_documents(src):
        """Serve the manuscript (ms), the figure (fig), the reviewer's PDF (rv) and EXTRA_DOCS, each with a two-page build on
        screen; the manuscript's PDF copy has OUTLINE. The documents, in the bar's order."""
        (src / "reviewer.pdf").write_bytes(minimal_pdf("reviewer"))
        for spec in EXTRA_DOCS:
            name = spec.rsplit(":", 1)[1]
            (src / name).write_bytes(minimal_pdf(name.split(".")[0]))
        docs = startup_documents.make_docs(
            ["ms=본문:main.tex", "rv=리뷰어:reviewer.pdf", *EXTRA_DOCS], src, ps.APP.C.paths
        )
        assert isinstance(docs, list), docs
        ms, rv, *extra = docs
        fig = helpers_figure.figure_doc(src, ps.APP.C.paths)
        # Two Markdown documents last (scene_markdown): one with a quote, raw HTML, an inline tag and an image, and one
        # past the nesting limit, shown as its source lines.
        (src / "notes.md").write_text(MD_NOTES, encoding="utf-8")
        (src / "deep.md").write_text("".join("  " * i + "- %d\n" % i for i in range(25)), encoding="utf-8")
        md = startup_documents.make_docs(["nt=노트:notes.md", "dp=깊은 목록:deep.md"], src, ps.APP.C.paths)
        assert isinstance(md, list), md
        ps.APP.set_docs([ms, fig, rv, *extra, *md])
        for D in (ms, fig, rv, *extra):
            helpers_figure.viewer_build(
                D, helpers_figure.BUILD1, helpers_figure.viewer_map() if D.has_element_map else None
            )
        (Path(ms.dir) / helpers_figure.BUILD1 / ms.pdf_name).write_bytes(outline_pdf(OUTLINE))
        return [ms, fig, rv, *extra]

    def tearDown(self):
        """Stop serving the documents, then BrowserBase's teardown."""
        ps.APP.set_docs(None)
        super().tearDown()

    def route(self, route):
        """A pick on the figure or the reviewer's PDF goes to the handler; the manuscript's gets BrowserBase's answer. While
        no_pins, the pin lists and the Trash are empty; while unread, a suggestion's read of its lines is refused."""
        rq = route.request
        u = urlparse(rq.url)
        if u.path == "/api/pick" and json.loads(rq.post_data or "{}").get("doc") in ("fig", "rv"):
            return self.forward(route)
        if self.no_pins and u.path in ("/api/pins", "/api/pins/dropped"):
            body = [] if u.path == "/api/pins" else {"dropped": []}
            return route.fulfill(status=200, headers={"content-type": "application/json"}, body=json.dumps(body))
        q = parse_qs(u.query)
        if self.unread and u.path == "/api/snippet" and q.get("text") == ["1"]:
            n = len(self.main.read_text(encoding="utf-8").splitlines())
            refused = {
                "error": "줄 범위가 파일(%d줄) 밖입니다: L%s-L%s" % (n, q["lo"][0], q["hi"][0]),
                "reason": "range_outside_file",
            }
            return route.fulfill(status=400, headers={"content-type": "application/json"}, body=json.dumps(refused))
        return super().route(route)

    def git(self, *args):
        """Run Git in the manuscript's repository; its stdout, stripped."""
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, text, author, message):
        """Write text to the manuscript and commit the manuscript's folder as author; the commit's hash."""
        self.main.write_text(text, encoding="utf-8")
        t = time.time() + 5
        os.utime(self.main, (t, t))
        self.git("add", self.main.parent.name)
        self.git("-c", "user.name=" + author, "-c", "user.email=a@example.com", "commit", "--quiet", "-m", message)
        return self.git("rev-parse", "HEAD")

    # ------------------------------------------------------------ reading
    def look(self, page, state, root=None):
        """READ root (a selector, or the whole page) in the light and the dark theme: the settled page in the theme on
        screen, then switched to the other one (SWITCH) and settled - one switch a state (LOOK). Each text under its ratio
        or not composited goes to self.short, each rule a held text used to self.used and each selector of UNPAINTED that
        excused something to self.excused."""
        read = []
        for _ in THEMES:
            if read:
                page.evaluate(SWITCH, next(t for t in THEMES if t not in read))
                settle(page)
            page.evaluate(SETTLED_STYLE)
            got = page.evaluate(LOOK, [root, list(UNPAINTED)])
            theme, out = got["theme"], got["out"]
            read.append(theme)
            if out is None:
                self.short.append("%s %s: nothing at %s" % (theme, state, root))
                continue
            self.rules.update(out["rules"])
            self.used.update(out["used"])
            self.excused.update(out["excused"])
            self.short.extend("%s %s %s: cannot composite %s" % (theme, self.device, state, b) for b in out["blind"])
            self.short.extend(
                "%s %s %s: %s '%s' %.2f < %s (%s on %s)"
                % (theme, self.device, state, t["where"], t["text"], t["ratio"], t["need"], t["fg"], t["bg"])
                for t in out["texts"]
                if t["ratio"] < t["need"]
            )
        self.assertCountEqual(read, THEMES, state)

    def hover(self, page, sel, state):
        """Move the mouse onto the first visible sel and READ it hovered (desktop only: touch answers no hover)."""
        if self.device != "desktop":
            return
        loc = page.locator(sel).first
        loc.scroll_into_view_if_needed()
        loc.hover()
        settle(page)
        self.assertTrue(loc.evaluate("e=>e.matches(':hover')"), sel)
        self.look(page, state, sel + ":hover")
        page.mouse.move(1, 1)

    def focus(self, page, sel, state):
        """Give the first sel the keyboard's focus (a key press first, so :focus-visible matches) and READ it."""
        page.keyboard.press("Shift")
        page.focus(sel)
        settle(page)
        self.assertTrue(page.evaluate("s=>document.querySelector(s).matches(':focus-visible')", sel), sel)
        self.look(page, state, sel + ":focus-visible")

    def show_doc(self, page, key):
        """Switch the viewer to document key and wait until its pages are there."""
        page.evaluate("k=>switchDoc(k)", key)
        page.wait_for_function("k=>DOC===k&&META&&META.doc===k&&document.querySelector('#p1')", arg=key)
        settle(page)

    # ------------------------------------------------------------ scenes
    def scene_list(self):
        """The pin list with every section open and four cards unfolded (a thread with a folded entry, a long post and a
        deleted pin's reference; the review; a suggested edit folded past five rows; one whose lines changed, with its
        warning badge and the warning line over its diff and its action, read on its own too, and its edit card's
        warning line); the review pin's change opened in its card; the review section picking, its rows (one ticked, one with no result) and its bar; a reply being written, with its mention list and its preview naming a stranger; the thread's edit
        card; a hovered card, done row and list tool; a banner of each kind on the list and a message on the status
        line; [도구 및 설정]; the desktop's search field and a search; the outline (hovered and focused entries, filtered to
        nothing) or the navigation sheet (likewise); the documents bar's popover, filtered to nothing; the Trash and a
        hovered trash row."""
        page = self.open(2, **DEVICES[self.device])
        page.evaluate("setSide(false)")
        settle(page)
        page.click(f'.mark-jump[data-id="{self.review}"]', timeout=5000)
        page.click(".mark-review .mark-change", timeout=5000)
        page.wait_for_selector(".review-change-after mark", timeout=5000)
        settle(page)
        self.look(page, "inline review comparison", ".mark-review")
        page.click(".mark-dismiss")
        page.evaluate(
            "ids=>{setSide(true); selectSection('open'); ids.forEach(i=>OPEN_CARDS.add(i)); drawPins();}",
            [self.thread, self.review, self.suggested, self.warned],
        )
        settle(page)
        self.look(page, "list")
        page.evaluate("id=>syncPinWalk(id)", self.thread)
        self.look(page, "pin navigation", ".pin-walk")
        self.look(page, "warning line", '.pin[data-id="%d"] .sg-warn' % self.warned)
        sheet = page.is_visible("#sheet-tabs")
        if sheet:
            page.click("#sheet-tabs [data-sec=review]")
        page.click('#review-pins .pin[data-id="%d"] [data-act=card-change]' % self.review)
        page.wait_for_selector("#review-pins .card-changes .review-change-detail")
        settle(page)
        self.look(page, "change in its card", "#review-pins .card-changes")
        page.click('#review-pins .pin[data-id="%d"] [data-act=card-change]' % self.review)
        page.evaluate("setReviewPicking(true)")
        # the box's label: its press area, 44px round the box on touch
        page.click('#review-pins label.rv-ck:has(input[data-pick="%d"])' % self.review)
        page.wait_for_selector('#review-pins .rv-row.on[data-id="%d"]' % self.review)
        settle(page)
        self.look(page, "review rows picking, one ticked", "#sec-review")
        page.evaluate("setReviewPicking(false)")
        settle(page)
        card = '#review-pins .pin[data-id="%d"]' % self.review
        page.click(card + " .acts [data-act=reply-open]")
        page.fill(card + " textarea.r-text", "@Bo")
        page.wait_for_selector("#mention-pop:not([hidden]) [data-act=mention-pick]")
        settle(page)
        self.look(page, "mention list", "#mention-pop")
        page.fill(card + " textarea.r-text", "@Bob Park 확인 부탁합니다 @없는사람 도요")
        page.wait_for_selector(card + " .m-preview:not([hidden])")
        settle(page)
        self.look(page, "reply box", card)
        if sheet:
            page.click("#sheet-tabs [data-sec=open]")
        page.evaluate("id=>openEdit(id)", self.thread)
        page.wait_for_selector(".edit .e-xp .xp-row")
        settle(page)
        self.look(page, "edit card", ".edit")
        page.keyboard.press("Escape")
        settle(page)
        page.evaluate("id=>openEdit(id)", self.warned)
        page.wait_for_selector(".edit .e-sg .sg-note.sg-note-warn:not([hidden])")
        settle(page)
        self.look(page, "warning edit card", ".edit .e-sg .sg-note")
        page.evaluate("cancelEdit()")
        settle(page)
        self.hover(page, '#pins .pin[data-id="%d"]' % self.thread, "card")
        self.hover(page, "#btn-reload", "list tool")
        self.hover(page, ".order-pick", "list order")
        if sheet:
            page.click("#sheet-tabs [data-sec=done]")
            self.look(page, "done tab", "#done-list")
        self.hover(page, "#done-list .arc-row", "done row")
        for kind in ("err", "warn", "ok", "info"):
            page.evaluate(
                "k=>bannerNote(NOTICE_HOST.LIST,'알림 제목 — 알림 설명',k,{label:'다시 시도',run:()=>{}},{literal:true})",
                kind,
            )
            settle(page)
            self.look(page, "banner " + kind, "#list .nt-banner")
        page.evaluate("()=>lineNote('상태 줄 알림 — 설명',NOTICE_KIND.WARN,{label:'보기',run:()=>{}},{literal:true})")
        settle(page)
        self.look(page, "status line", "#status")
        page.click("#btn-settings")
        page.wait_for_selector("#more[open][data-group=settings]")
        settle(page)
        self.look(page, "settings", "#more")
        page.route(
            "**/api/update/check",
            lambda route: route.fulfill(json=dict(status="available", current="1.0.0", latest="1.1.0")),
        )
        page.click("#update-check")
        page.wait_for_selector("#update-notes")
        settle(page)
        self.look(page, "update available", "#update-panel")
        page.click("#update-cancel")
        for group in ("document", "view", "pins"):
            page.click(f"#more-groups [data-group={group}]")
            settle(page)
            self.look(page, group + " tools", "#more")
        page.keyboard.press("Escape")
        settle(page)
        if self.device == "desktop":
            self.look(page, "search field", "#doc-nav")
            page.click("#p1")
            search_shortcut(page)
            page.fill("#search-q", "Page")
            page.wait_for_function("/^\\d+\\/\\d+$/.test(document.querySelector('#search-count').textContent)")
            settle(page)
            self.look(page, "search", "#doc-nav")
            page.keyboard.press("Escape")
            settle(page)
        if page.locator("#nav-toc-toggle").is_visible():
            if page.get_attribute("#nav-toc-toggle", "aria-expanded") != "true":
                page.click("#nav-toc-toggle")
            page.wait_for_selector("#outline-items button")
            settle(page)
            self.look(page, "outline", "#outline")
            self.hover(page, "#outline-items button:not(.ol-active)", "outline entry")
            self.focus(page, "#outline-items button:not(.ol-active)", "outline entry")
            page.fill("#outline-search", "없는 절")
            page.wait_for_selector("#outline-items.outline-empty")
            settle(page)
            self.look(page, "outline, no match", "#outline")
            page.evaluate(GROUPED_OUTLINE)
            page.fill("#outline-search", "Results")
            page.wait_for_selector("#outline-items .ol-grp")
            settle(page)
            self.look(page, "outline, a name in two groups", "#outline")
            page.evaluate(OWN_OUTLINE)
            page.fill("#outline-search", "")
        if page.is_visible("#sheet-tabs"):
            page.click("#nav-side:visible, #btn-side:visible")
        if page.locator("#btn-pos").is_visible():
            page.click("#btn-pos")
            page.click("#ns-outline-toggle")
            page.wait_for_selector("#nav-sheet[open] #ns-outline-items button")
            settle(page)
            self.look(page, "navigation sheet", "#nav-sheet")
            page.fill("#ns-outline-search", "없는 절")
            page.wait_for_selector("#ns-outline-items.outline-empty")
            settle(page)
            self.look(page, "navigation sheet, no match", "#nav-sheet")
            page.evaluate(GROUPED_OUTLINE)
            page.fill("#ns-outline-search", "Results")
            page.wait_for_selector("#ns-outline-items .ol-grp")
            settle(page)
            self.look(page, "navigation sheet, a name in two groups", "#nav-sheet")
            page.evaluate(OWN_OUTLINE)
            page.fill("#ns-outline-search", "")
            page.keyboard.press("Escape")
            settle(page)
        if page.locator("#doc-more").is_visible():
            page.click("#doc-more")
            page.wait_for_selector("#doc-pop:not([hidden]) .dp-row")
            settle(page)
            self.look(page, "documents popover", "#doc-pop")
            self.hover(page, "#doc-pop .dp-row:not(.on)", "documents popover row")
            page.fill("#doc-pop-in", "없는 문서")
            page.wait_for_selector("#doc-pop-none:not([hidden])")
            settle(page)
            self.look(page, "documents popover, no match", "#doc-pop")
            page.keyboard.press("Escape")
            settle(page)
        page.evaluate("openTrash()")
        page.wait_for_selector("#trash[open] .arc-row")
        settle(page)
        self.look(page, "trash", "#trash")
        self.hover(page, "#trash .arc-row", "trash row")
        page.context.close()

    def scene_composer(self):
        """A picked line's composer: on the desktop the selection popover of a real drag first; the excerpt's band and its
        dimmed neighbours, a hovered and a focused neighbour, the hovered [핀 저장] with its shortcut; the verdict row and
        its reason with the kind a question and with [제안 수정] on, and the suggestion's editor - read-only and empty while
        its first read of the lines fails, then filled; a band widened until it folds and overlaps the thread's pin, and a
        note tagging one of the two Sam Jungs, whose preview line says what joining that pin and a separate save each do."""
        page = self.open(2, **DEVICES[self.device])
        if self.device == "desktop":
            # A drag offers its pick modes only over a page whose text the PDF worker has read, and settle() does not wait
            # for that worker: with a slow one the modes were missing from the walk.
            until(page, "!!dragPage(1)?.page")
            box = page.locator("#p1").bounding_box()
            x, y = box["x"] + box["width"] * 0.2, box["y"] + box["height"] * 0.3
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 120, y + 30, steps=8)
            page.mouse.up()
            page.wait_for_selector("#sel-pop:not([hidden])")
            page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
            settle(page)
            self.look(page, "selection popover", "#sel-pop")
            page.click("#sel-pop [data-act=pop-more]")
        else:
            page.evaluate("()=>{LAST_POINTER='touch'; pick({page:1,x0:10,y0:10,x1:200,y1:60});}")
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo&&document.querySelector('#c-xp .xp-row.ctx')")
        settle(page)
        self.look(page, "composer")
        self.hover(page, "#c-xp .xp-row.ctx", "excerpt neighbour")
        self.hover(page, "#btn-save", "save button")
        self.focus(page, "#c-xp .xp-row.ctx", "excerpt neighbour")
        page.click('#c-kind button[data-kind="question"]')
        page.wait_for_selector("#c-verdict-row .vd-why")
        settle(page)
        self.look(page, "question's verdict row", "#composer")
        page.click('#c-kind button[data-kind="fix"]')
        self.unread = True  # the editor's first read fails: it stays empty and read-only, its line says why
        page.click("#c-sg-tg")
        page.wait_for_selector("#c-sg-text[readonly] + #c-sg-note:not([hidden]) button")
        settle(page)
        self.look(page, "suggestion not read", "#composer")
        self.unread = False
        page.click("#c-sg-note button")  # [원문 다시 읽기]
        page.wait_for_selector("#c-sg:not([hidden]) #c-sg-text:not([readonly])")
        settle(page)
        self.look(page, "suggestion on", "#composer")
        page.click("#c-sg-tg")
        settle(page)
        for _ in range(5):  # widen the band downwards past five lines: it folds, and [원문 펼치기] offers the rest
            hi = page.evaluate("COMPOSE.current.hi")
            page.click('#c-xp .xp-row.ctx[data-line="%d"]' % (hi + 1))
            page.wait_for_function("n=>COMPOSE.current.hi===n", arg=hi + 1)
            settle(page)
        page.wait_for_selector("#c-xp .xp-fold")
        settle(page)
        self.look(page, "folded excerpt", "#composer")
        # The band now overlaps the thread's pin: a note may join it. One Sam Jung picked from the @-list is told by joining
        # and has a separate save - the preview's two groups, apart (.m-sep), each name with its login (.ml).
        page.wait_for_selector("#c-overlap:not([hidden])")
        page.fill("#note", "@Sam")
        page.wait_for_selector("#mention-pop:not([hidden]) [data-act=mention-pick]")
        at = page.evaluate("l=>MENTION.items.findIndex(p=>p.login===l)", SAM1["Tailscale-User-Login"])
        page.click('#mention-pop [data-act=mention-pick][data-i="%d"]' % at)
        page.wait_for_selector("#note-mentions .m-sep")
        settle(page)
        self.look(page, "note that may join a pin", "#composer")
        page.context.close()

    def scene_documents(self):
        """The reviewer's PDF: its page verdict lines (a hovered word) - on the desktop also its verdict panel and summaries
        in a 1920 window - and a composer on an area of it, where a suggestion cannot go; the figure with a
        composer on one of its elements (the element's path)."""
        page = self.open(2, **DEVICES[self.device])
        self.show_doc(page, "rv")
        page.wait_for_selector("#doc .pv")
        settle(page)
        self.look(page, "page verdict lines", "#doc")
        self.hover(page, "#doc .pv button", "page verdict word")
        if (
            self.device == "desktop"
        ):  # a wide desktop's room beside the pages: the verdict panel and the summaries (§판정 패널)
            size = page.viewport_size
            page.set_viewport_size({"width": 1920, "height": 1080})
            page.wait_for_selector("#pv-panel")
            settle(page)
            self.look(page, "page verdict panel and summaries", "#doc")
            page.set_viewport_size(size)
            page.wait_for_selector("#doc .pgw>.pv")
            settle(page)
        ptr = "mouse" if self.device == "desktop" else "touch"
        page.evaluate(
            "p=>{LAST_POINTER=p; pick({doc:'rv',page:1,pdf_build:META.pages_build,x0:60,y0:60,x1:300,y1:120,frac:[0.1,0.08,0.4,0.08]});}",
            ptr,
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking&&!document.querySelector('#c-sg-why').hidden")
        page.evaluate("setSide(true)")
        settle(page)
        self.look(page, "composer on a PDF area", "#composer")
        page.keyboard.press("Escape")
        self.show_doc(page, "fig")
        page.evaluate(
            "p=>{LAST_POINTER='%s'; pick({doc:'fig',page:1,pdf_build:META.pages_build,x0:p[0]*META.pages[0].pt_w,"
            "y0:p[1]*META.pages[0].pt_h,x1:(p[0]+p[2])*META.pages[0].pt_w,y1:(p[1]+p[3])*META.pages[0].pt_h,frac:p});}"
            % ptr,
            list(helpers_figure.CELL_DRAG),
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking&&!document.querySelector('#c-path').hidden")
        page.evaluate("setSide(true)")
        settle(page)
        self.look(page, "composer on a figure element", "#composer")
        page.context.close()

    def scene_split(self):
        """Read the desktop split view's tab labels, page indicator and PDF search count."""
        page = self.open(2, **DEVICES[self.device])
        page.click("#split-open")
        page.wait_for_selector("#split-body .sp-pg img")
        for doc in ("ms", "fig"):
            page.wait_for_selector(f"#doc-links [data-doc={doc}] .tab-pane")
        settle(page)
        self.look(page, "split document tabs", "#doc-links")
        self.look(page, "split pane header", "#split-head")
        page.select_option("#split-doc", "ms")
        page.click("#split-search-open")
        page.fill("#split-search-q", "Page")
        page.wait_for_function("document.querySelector('#split-search-count').textContent === '1/2'")
        settle(page)
        self.look(page, "split pane search results", "#split-search")
        page.context.close()

    def scene_changes(self):
        """The changes view: its commit list with the painted range, each commit row hovered; the source diff's added and
        removed rows; the paragraphs of a HWP or Word document in its place (PARAGRAPH_CHANGES); the review pin's diff, its
        range highlighted on an unchanged line, and its comparison with the [커밋 전체 비교] toggle off."""
        page = self.open(2, **DEVICES[self.device])
        if page.locator("#view-revisions").is_visible():
            page.click("#view-revisions")
        else:
            page.click("#btn-pos")
            page.locator("#nav-sheet [data-mode=revisions]").click()
        page.wait_for_function(
            "REVISION_VIEW.rowsDoc===DOC&&REVISION_VIEW.commit!==''&&document.querySelector('#revision-commits .rc-row.in')"
        )
        settle(page)
        self.look(page, "changes", "#revision-view")
        for n in (1, 2, 3):
            self.hover(page, "#revision-commits .rc-entry:nth-child(%d) .rc-row" % n, "commit row %d" % n)
        self.hover(page, "#revision-commits .rc-row.in", "painted commit row")
        page.click("#revision-source-tab")
        page.wait_for_selector("#revision-diff .rd-add")
        settle(page)
        self.look(page, "source diff", "#revision-view")
        page.evaluate(PARAGRAPH_CHANGES)
        page.wait_for_selector("#revision-diff.pd .pd-note")
        page.wait_for_selector("#revision-diff.pd .pd-same")
        settle(page)
        self.look(page, "changed paragraphs", "#revision-view")
        page.evaluate("id=>showChange(id)", self.review)
        page.wait_for_selector("#revision-diff .rd-pin.rd-context")
        settle(page)
        self.look(page, "pin's diff", "#revision-view")
        page.click("#revision-pdf-tab")
        page.wait_for_selector("#revision-whole:not([hidden])")
        settle(page)
        self.look(page, "pin's comparison", "#revision-controls")
        page.context.close()

    def scene_markdown(self):
        """A Markdown document as the browser draws it: a quote, a raw HTML placeholder, an inline tag, an image's stand-in,
        an inert link and a closed run of raw HTML blocks; and a document past a limit as its numbered source lines under the
        line naming the limit."""
        page = self.open(2, **DEVICES[self.device])
        for key, state in (("nt", "Markdown document"), ("dp", "Markdown source lines")):
            page.evaluate("k=>switchDoc(k)", key)
            page.wait_for_function(
                "k=>DOC===k&&MARKDOWN_VIEW.shown===k&&!MARKDOWN_JOB&&!!document.querySelector('article#md')",
                arg=key,
            )
            settle(page)
            self.look(page, state, "#doc")
        page.context.close()

    def scene_find(self):
        """The pin list's find: a tab that holds no result beside one that does, the empty field's hint, and a word a card
        holds past the part of its quote that shows, said on a line of its own."""
        page = self.open(2, **DEVICES[self.device])
        page.evaluate("setSide(true)")
        page.click("#find-open")
        settle(page)
        self.look(page, "find opened", "#list-tools")
        page.fill("#find-q", "없는말")
        settle(page)
        self.look(page, "nothing found")
        page.evaluate(
            "id=>{const p=findAnyPin(id); p.quote='가'.repeat(60)+' 숨은말'; $('#find-q').value='숨은말';"
            " $('#find-q').dispatchEvent(new Event('input'));}",
            self.review,
        )
        page.evaluate("selectSection('review'); drawPins();")
        settle(page)
        page.wait_for_selector("#review-pins .find-in mark")
        self.look(page, "found out of sight", "#review-pins")
        page.context.close()

    def scene_empty(self):
        """An instance with no pins at all, as its pin lists answer (no_pins): the panel's hint on how to make one."""
        self.no_pins = True
        try:
            page = self.open(0, **DEVICES[self.device])
            page.evaluate("setSide(true)")
            page.wait_for_selector("#empty:not([hidden])")
            settle(page)
            self.look(page, "no pins")
            page.context.close()
        finally:
            self.no_pins = False

    def scene_access(self):
        """The owner's access screen (js/access/): the lists of an instance that still runs on --allow with the band, a hovered
        member row, and the transition's two columns - the rows, notes, the locked owner and the summary read in both
        themes."""
        # people.json is the roster the walk's setUp recorded its people into: Alice becomes the owner in it, and the
        # file is put back as it was when the scene ends (the scenes after it mention those people)
        path = ps.APP.C.people_file
        before = path.read_text(encoding="utf-8")
        roster = json.loads(before)
        for person in roster["people"]:
            if person["login"] == "alice@example.com":
                person["role"] = "owner"
        path.write_text(json.dumps(roster), encoding="utf-8")
        listed = TailnetDirectory((TailnetUser("erin@example.com", "Erin Han", None),), True, None)
        try:
            with mock.patch.object(ps, "read_tailnet_directory", return_value=listed):
                page = self.open(0, **DEVICES[self.device])
                page.wait_for_selector("#m-access", state="attached")
                page.click("#btn-settings")
                page.click("#m-access")
                page.wait_for_selector("#access[open] #access-body .acc-sec")
                settle(page)
                self.look(page, "access", "#access")
                self.hover(page, "#access .acc-row", "access row")
                page.click('[data-act="access-manage"]')
                page.wait_for_selector("#access-body .acc-cols")
                settle(page)
                self.look(page, "access transition", "#access")
                page.click('[data-act="access-manage-apply"]')  # the switch goes through: its outcome block
                page.wait_for_selector("#access-body .acc-result")
                settle(page)
                self.look(page, "access result", "#access")
                page.context.close()
        finally:
            path.write_text(before, encoding="utf-8")
            ps.APP.C.access_file.unlink(missing_ok=True)

    def scene_queue(self):
        """The pins kept while cut off (js/offline/view.ts): their marks on the page, one waiting and one held, and their
        rows in the panel - a waiting one, a held one with its reason, one drawn on another PDF, one with no note, and
        one on a page the document does not have, whose place is words and no link."""
        page = self.open(0, **DEVICES[self.device])
        page.evaluate(
            QUEUE_SEED,
            [
                {"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "quote": "Line 5 of the text", "note": "a waiting pin"},
                {
                    "page": 1,
                    "frac": [0.2, 0.4, 0.5, 0.05],
                    "quote": "Line 9",
                    "note": "held",
                    "held": True,
                    "why": "gone",
                },
                {
                    "page": 1,
                    "frac": [0.2, 0.6, 0.5, 0.05],
                    "quote": "another PDF",
                    "note": "",
                    "build": "pages-20200101000000",
                },
                {"page": 9, "frac": [0.2, 0.2, 0.5, 0.05], "quote": "past the document", "note": "no such page"},
            ],
        )
        page.evaluate("setSide(true)")
        page.wait_for_selector("#queue-rows>.qrow")
        settle(page)
        self.look(page, "kept pins")
        page.context.close()

    def walk(self):
        """Run the shared scenes on desktop and phone, the split on desktop, and the list on foldable and tablet."""
        self.short, self.used, self.rules, self.excused = [], set(), set(), set()
        for self.device in DEVICES:
            self.scene_list()
            if self.device in ("fold", "tablet"):
                continue
            if self.device == "desktop":
                self.scene_split()
            self.scene_find()
            self.scene_composer()
            self.scene_documents()
            self.scene_changes()
            self.scene_markdown()
            self.scene_empty()
            self.scene_queue()
            self.scene_access()


class RenderedSecondaryContrast(ContrastWalk):
    """The walk on a desktop, a phone and a foldable, in both themes."""

    def test_small_text_reads_at_4_5_to_1_as_drawn_and_every_rule_that_dims_text_is_accounted_for(self):
        """No text the walk reads is under its ratio or over what it cannot composite; every rule that sets text in the
        muted or subtle colour or sets an opacity was used by text the walk held, or is in NOT_WALKED - which names only
        rules the page has and the walk does not reach, and whose colour, faded by its selector's opacity, reads at 4.5:1
        (an icon's 3:1) on every one of SURFACES in both themes; and every selector of UNPAINTED excused what is under
        text the walk read."""
        self.walk()
        with self.subTest("contrast as drawn"):
            self.assertEqual(self.short, [])
        with self.subTest("every dimming rule walked or excused"):
            unwalked = self.rules - self.used
            self.assertEqual(
                sorted(unwalked - set(NOT_WALKED)), [], "walk these rules' text, or excuse them in NOT_WALKED"
            )
            self.assertEqual(sorted(set(NOT_WALKED) - unwalked), [], "excused, but missing from the page or walked")
        with self.subTest("every element UNPAINTED names is under text the walk reads"):
            self.assertEqual(
                sorted(set(UNPAINTED) - self.excused), [], "in UNPAINTED, but under no text the walk reads"
            )
        with self.subTest("excused rules on the plain surfaces"):
            page = self.open(2)
            named = [[key, need] for key, (need, _) in NOT_WALKED.items() if need]
            low = []
            for theme in THEMES:
                page.evaluate("t=>setTheme(t)", theme)
                settle(page)
                low += ["%s %s" % (theme, x) for x in page.evaluate(PAIRS, [named, list(SURFACES)])]
            self.assertEqual(low, [])


class WalkCatchesDimmedText(ContrastWalk):
    """The walk composites what #277 found it missing, and reads what a text-node walk misses."""

    # The two regressions #277 names: a commit row's hover painted in the text colour, and the excerpt's context line
    # numbers faded to 10% - added after the page's own rules, so they win.
    BROKEN = "@media (hover:hover){button.rc-row:hover{background:var(--foreground)}}.xp-row.ctx .ln{opacity:.1}"
    # Text a text-node walk would miss or misjudge, faint on white: over a gradient and under a mask (not composited),
    # generated by ::before, a field's value and placeholder, an SVG text's fill; and two rules whose colour reaches the
    # subtle and the muted token through custom properties - one aliased, one set on an ancestor over a :root default.
    CASES = """<style>
      #zz-cases{position:fixed;left:0;top:0;z-index:99999;width:320px;padding:8px;background:#fff;color:#000;font-size:12px}
      #zz-grad{background-image:linear-gradient(#fff,#f4f4f4)}
      #zz-mask{-webkit-mask-image:linear-gradient(#000,#000);mask-image:linear-gradient(#000,#000)}
      #zz-before::before{content:'generated text';color:#e0e0e0}
      #zz-value,#zz-ph{display:block;color:#e0e0e0;background:#fff;border:1px solid #000;font-size:12px}
      #zz-ph::placeholder{color:#e8e8e8}
      #zz-svg text{fill:#e4e4e4;font-size:12px}
      #zz-alias{--zz-helper:var(--subtle-foreground)} #zz-alias span{color:var(--zz-helper)}
      :root{--zz-local:#000} #zz-scope{--zz-local:var(--muted-foreground)} #zz-scope span{color:var(--zz-local)}
    </style><div id="zz-cases"><p id="zz-grad">gradient text</p><p id="zz-mask">masked text</p><p id="zz-before"></p>
      <input id="zz-value" value="value text"><input id="zz-ph" placeholder="placeholder text">
      <svg id="zz-svg" width="200" height="20"><text x="0" y="14">svg text</text></svg>
      <p id="zz-alias"><span>alias text</span></p><p id="zz-scope"><span>scoped text</span></p></div>"""

    def open(self, n_open, **kw):
        """Open the viewer with BROKEN appended to its styles."""
        kw["init"] = (
            "document.addEventListener('DOMContentLoaded',()=>{const s=new CSSStyleSheet();"
            "s.replaceSync(%s);document.adoptedStyleSheets=[...document.adoptedStyleSheets,s];});"
            % json.dumps(self.BROKEN)
        )
        return super().open(n_open, **kw)

    def test_a_painted_hover_and_a_faded_line_number_fail_the_walk(self):
        """With BROKEN applied, the desktop walk reports the hovered commit rows' text and the dimmed line numbers."""
        self.short, self.used, self.rules, self.excused = [], set(), set(), set()
        self.device = "desktop"
        self.scene_composer()
        self.scene_changes()
        self.assertTrue(any("excerpt neighbour" in s and "span.ln" in s for s in self.short), self.short)
        self.assertTrue(any("composer" in s and "xp-row.ctx > span.ln" in s for s in self.short), self.short)
        self.assertTrue(any("commit row" in s and "rc-code" in s for s in self.short), self.short)

    def test_text_beyond_text_nodes_and_colours_behind_custom_properties_are_read(self):
        """CASES on the page: the gradient's and the mask's text are reported as not composited; the generated text, the
        value, the placeholder and the SVG text as under 4.5:1; the aliased rule counts as dimming, and the rule whose
        custom property an ancestor sets counts as used where it draws."""
        self.short, self.used, self.rules, self.excused = [], set(), set(), set()
        self.device = "desktop"
        page = self.open(2)
        put_cases(page, self.CASES)
        settle(page)
        self.look(page, "cases", "#zz-cases")
        light = [s for s in self.short if s.startswith("light ")]
        for what, mark in (
            ("gradient", "gradient text' over background-image"),
            ("mask", "masked text' over mask"),
            ("::before", "p#zz-before::before 'generated text'"),
            ("value", "input#zz-value 'value text'"),
            ("placeholder", "input#zz-ph::placeholder 'placeholder text'"),
            ("svg", "text 'svg text'"),
        ):
            with self.subTest(what):
                self.assertTrue(any(mark in s for s in light), light)
        self.assertIn("#zz-alias span", self.rules)
        self.assertIn("#zz-scope span", self.used)

    # What the compositing cannot paint, in the places #289 found it unasked - each was skipped or passed: a pseudo-element's
    # own gradient, an SVG text's gradient fill and a filled text's gradient stroke, a background and a text colour in a
    # colour space rgba() does not read, and a gradient further up than an element UNPAINTED excuses (whose excuse covers
    # its own filter, not the gradient); with a placeholder faded by its own opacity, which the compositing left out.
    UNPAINTED_CASES = """<style>
      #zz-blind{position:fixed;left:0;top:0;z-index:99999;width:320px;padding:8px;background:#fff;color:#000;font-size:12px}
      #zz-pseudo::before{content:'pseudo text';color:#000;background-image:linear-gradient(#fff,#fff)}
      #zz-fill text{font-size:12px}
      #zz-space{background-color:oklch(1 0 0)} #zz-ink{color:oklch(0 0 0)}
      #zz-outer{background-image:linear-gradient(#fff,#fff)} #zz-inner{filter:brightness(1)}
      #zz-fade{display:block;color:#000;background:#fff;border:1px solid #000;font-size:12px}
      #zz-fade::placeholder{color:#000;opacity:.1}
    </style><div id="zz-blind"><p id="zz-pseudo"></p>
      <svg id="zz-fill" width="200" height="40"><defs><linearGradient id="zz-g"><stop offset="0" stop-color="#000"/>
        <stop offset="1" stop-color="#000"/></linearGradient></defs><text x="0" y="14" fill="url(#zz-g)">gradient fill</text>
        <text x="0" y="34" fill="#000" stroke="url(#zz-g)">stroked text</text></svg>
      <p id="zz-space">space text</p><p id="zz-ink">ink text</p>
      <div id="zz-outer"><div id="zz-inner"><p>nested text</p></div></div>
      <input id="zz-fade" placeholder="faded placeholder"></div>"""

    def test_what_cannot_be_composited_is_reported_wherever_it_is(self):
        """UNPAINTED_CASES on the page with #zz-inner excused: every text drawn in or over a paint the compositing cannot
        read is reported as not composited - the gradient above the excused element too, the excused filter not - and
        the faded placeholder is under 4.5:1. The excuse is counted as used."""
        self.short, self.used, self.rules, self.excused = [], set(), set(), set()
        self.device = "desktop"
        page = self.open(2)
        put_cases(page, self.UNPAINTED_CASES)
        settle(page)
        with mock.patch.dict(UNPAINTED, {"#zz-inner": "a synthetic excuse"}):
            self.look(page, "cases", "#zz-blind")
        light = [s for s in self.short if s.startswith("light ")]
        for what, mark in (
            ("a pseudo-element's gradient", "p#zz-pseudo::before 'pseudo text' over ::before background-image"),
            ("an svg gradient fill", "'gradient fill' drawn in url("),
            ("an svg gradient stroke over a fill", "'stroked text' drawn in fill rgb(0, 0, 0) and stroke url("),
            ("a background colour it cannot read", "'space text' over background-color oklch("),
            ("a text colour it cannot read", "'ink text' drawn in oklch("),
            ("a gradient above an excused element", "'nested text' over background-image on div#zz-outer"),
            ("a placeholder's opacity", "input#zz-fade::placeholder 'faded placeholder'"),
        ):
            with self.subTest(what):
                self.assertTrue(any(mark in s for s in light), light)
        self.assertFalse(any("on div#zz-inner" in s for s in light), light)
        self.assertEqual(self.excused, {"#zz-inner"})
