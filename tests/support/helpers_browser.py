"""Shared fixtures of the real-browser tests: one browser launcher for every test class, and BrowserBase -
the real viewer against the in-process server.

Every browser test class uses them (test_brand, test_i18n, test_viewer, test_viewer_input, test_viewer_browser).
Chromium is $LIMN_CHROMIUM, a system Chrome/Chromium, or Playwright's bundled one (`playwright install chromium`), in
that order. Without Playwright or a browser the class is skipped, unless
LIMN_TEST_REQUIRE_BROWSER=1 (CI), where that is a failure. Classes selecting Firefox or WebKit use Playwright's
bundled engine (`playwright install firefox webkit`). Every class that launches a browser carries the pytest marker
`browser`, so `pytest -m "not browser"` runs the rest. Chromium keeps the font's own advances (CHROMIUM_ARGS), so a width
a test fixes does not depend on which of those binaries a machine has.

The browser tests never wait a fixed time for the page to get somewhere: they wait on the state the next step reads (a
variable the viewer sets, an element, the page having settled - settle()). The one fixed wait left is nothing_follows(),
for an event only the browser would send (a click it synthesizes from a tap, a back navigation from a swipe), which no
page state announces (docs/handbook/verification.md §브라우저 테스트의 기다림).
"""

import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

import pytest

from limn.builds.document_store import cur_pages
from limn.pins.location import tex_blocks
from limn.platform.files import file_in_tree, tex_lines

from helpers import ApplicationFixture, blank_png, kept_lines_changed, ps, run_config, serve_viewer, split_resp
from helpers_access import ALICE, reset_access, talk_to
from helpers_browser_font import use_test_font, wait_test_font
from helpers_csp import report_only, watching

# Chromium's flags. Playwright's bundled headless shell hints in full by default, whatever fontconfig says, and rounds every
# glyph's advance to a whole pixel: the same bundled face then measures other widths than in Chrome, and the checks that fix
# a layout from widths pick another step (docs/handbook/verification.md §브라우저 테스트의 글자 너비).
CHROMIUM_ARGS = ["--no-sandbox", "--font-render-hinting=none"]

# The timers settle() waits for: the viewer's debounces, slides and long-press timers run 0-1000ms. Longer ones are
# lifetimes no test waits out - an undo's 6s window, a tooltip's 4s.
IDLE_TIMER_MS = 1000

# Counts the page's pending work for settle(): every short timer not yet run, every fetch whose body has not been read to
# its end, and every read of a body, a piece of one or a Blob that has no result yet (each released one task later, so the
# caller's own continuation has run as well). The page reads an answer in pieces and those as a Blob (platform/api.ts
# readBody), which on a busy machine ends well after the watch's own copy of the body. Installed as an init script after any
# other (watch_idle), so it wraps whatever a test put in front of fetch and counts what the viewer waits for. On a page with
# a clock of its own (Playwright's __pwClock: BrowserBase.open's clock) the animation frames asked for count too: they come
# on that clock's time, and the browser's two frames in a row, which QUIET sees, can both pass before one does.
IDLE_WATCH = (
    """(() => {
  const w = window, idle = w.__limnIdle = {timers: new Set(), asked: new Set(), fetches: 0, quiet: 0};
  const setT = w.setTimeout, clearT = w.clearTimeout, fetch0 = w.fetch;
  w.setTimeout = function (fn, ms, ...args) {
    const d = ms === undefined ? 0 : Number(ms);
    if (typeof fn !== 'function' || !(d <= %d)) return setT.call(w, fn, ms, ...args);
    const id = setT.call(w, function () { idle.timers.delete(id); return fn.apply(this, args); }, ms);
    idle.timers.add(id);
    return id;
  };
  w.clearTimeout = function (id) { idle.timers.delete(id); return clearT.call(w, id); };
  if (w.__pwClock) {
    const frame = w.requestAnimationFrame, dropFrame = w.cancelAnimationFrame;
    w.requestAnimationFrame = function (fn) {
      const id = frame.call(w, function (at) { idle.asked.delete(id); return fn(at); });
      idle.asked.add(id);
      return id;
    };
    w.cancelAnimationFrame = function (id) { idle.asked.delete(id); return dropFrame.call(w, id); };
  }
  const done = () => { setT.call(w, () => { idle.fetches--; }, 0); };
  for (const [kind, ways] of [[w.Response, ['json', 'text', 'arrayBuffer', 'blob']], [w.Blob, ['text', 'arrayBuffer']],
    [w.ReadableStreamDefaultReader, ['read']]]) {
    for (const way of ways) {
      const read = kind.prototype[way];
      kind.prototype[way] = function (...a) {
        const body = read.apply(this, a);
        idle.fetches++;
        body.then(done, done);
        return body;
      };
    }
  }
  w.fetch = function (...a) {
    idle.fetches++;
    let p;
    try { p = fetch0.apply(w, a); } catch (e) { done(); throw e; }
    p.then(r => r.clone().arrayBuffer()).then(done, done);
    return p;
  };
})()"""
    % IDLE_TIMER_MS
)

# settle()'s check, run on every animation frame: nothing pending (IDLE_WATCH), no web font loading (the bundled
# Pretendard's slices load as their characters first show, and the text swaps from a fallback when they arrive -
# docs/handbook/viewer.md §글꼴), no finite CSS animation or transition running (an infinite one - a spinner - never
# ends) and the boot done with PDF.js, on two frames in a row, so that a requestAnimationFrame callback queued behind the
# first check has run too. An animation on an element the browser skips (inside content-visibility: auto far from the view,
# as a far page line) is not waited for: Firefox keeps it running at its first frame until the element is drawn again.
# The boot imports PDF.js (bootVector, in the same task as META's arrival), which is neither a fetch nor a timer. The open that
# follows takes a new VECTOR_PDF.gen and forgets the outline, so what a test drew or loaded before it went: an outline's rows, a
# stand-in document. Once it has the module or has given up on it, the viewer starts no open of its own.
QUIET = """() => {
  const idle = window.__limnIdle;
  if (!idle) throw new Error('settle(): this page has no idle watch - add it to the context with watch_idle()');
  const drawn = t => !t || !t.checkVisibility || t.checkVisibility({contentVisibilityAuto: true});
  const moving = document.getAnimations().filter(a => a.playState === 'running' && a.effect
    && a.effect.getComputedTiming().iterations !== Infinity && drawn(a.effect.target));
  const fonts = document.fonts.status === 'loaded', vec = window.__pinVec;
  const booting = !!vec && typeof META !== 'undefined' && !!META && vec.lib === null && vec.failed === null;
  idle.frames++;
  idle.left = {timers: idle.timers.size, asked_frames: idle.asked.size, fetches: idle.fetches, fonts: !fonts, pdfjs: booting,
    moving: moving.map(a => a.animationName || a.transitionProperty || 'animation')};
  idle.quiet = idle.timers.size === 0 && idle.asked.size === 0 && idle.fetches === 0 && fonts && !moving.length && !booting ? idle.quiet + 1 : 0;
  return idle.quiet >= 2;
}"""
# What QUIET saw on its last frame, and how many frames it saw, as settle()'s timeout says them.
QUIET_LEFT = "() => JSON.stringify({frames: window.__limnIdle.frames, left: window.__limnIdle.left})"


# ---------------------------------------------------------------- layout probes shared by the browser test files
# The heights the cards the browser skips stand at (--card-h), and those they have once drawn, in whole pixels.
KEPT_AND_REAL = """() => {const far = [...document.querySelectorAll('#list .pin.card.lazy')];
  const kept = far.map(card => Math.round(parseFloat(card.style.getPropertyValue('--card-h'))));
  const inner = card => {const s = getComputedStyle(card);
    return card.getBoundingClientRect().height - ['paddingTop', 'paddingBottom', 'borderTopWidth', 'borderBottomWidth']
      .reduce((sum, side) => sum + parseFloat(s[side]), 0);};
  far.forEach(card => card.classList.remove('lazy'));
  const real = far.map(card => Math.round(inner(card)));
  far.forEach(card => card.classList.add('lazy'));
  return [kept, real];}"""
# Every visible element matching the selector whose tap area is under 44px wide or high, as "name WxH(hit wxh)": from its
# centre, the px that still answer it going left/right/up/down (each side counted to 60px), as the diagnosis measured them - the
# touch twin of DesktopMisc's 24px probe. A hit area may sit off-centre (the sheet's tool bar reaches only downwards).
MISSES_44 = """sel => {
  const out = [];
  const own = (e, x, y) => { if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return false;
    const h = document.elementFromPoint(x, y); return !!h && (h === e || e.contains(h)); };
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect(); if (!r.width || !r.height || getComputedStyle(e).visibility === 'hidden') continue;
    if (r.top < 0 || r.bottom > innerHeight || r.left < 0 || r.right > innerWidth) continue;
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2; let l = 0, ri = 0, u = 0, d = 0;
    if (own(e, cx, cy)) { while (l < 60 && own(e, cx - l - 1, cy)) l++; while (ri < 60 && own(e, cx + ri + 1, cy)) ri++;
      while (u < 60 && own(e, cx, cy - u - 1)) u++; while (d < 60 && own(e, cx, cy + d + 1)) d++; }
    const w = l + ri + 1, h = u + d + 1;
    if (w < 44 || h < 44) out.push((e.id ? '#' + e.id : e.className) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height) + '(hit ' + w + 'x' + h + ')');
  }
  return out; }"""
# The mouse twin of MISSES_44 (WCAG 2.5.8): every visible element matching the selector that does not answer a click 11.5px
# left, right, over and under its centre, as "class text".
MISSES_24 = """sel => [...document.querySelectorAll(sel)].filter(e => {const r = e.getBoundingClientRect();
  if (!r.width || !r.height) return false; const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  return ![[-11.5, 0], [11.5, 0], [0, -11.5], [0, 11.5]].every(([dx, dy]) => {const h = document.elementFromPoint(cx + dx, cy + dy);
    return !!h && (h === e || e.contains(h));});}).map(e => e.className + ' ' + e.textContent.trim())"""
# Every visible segmented control under root, as drawn: its drawn track (a ladder's .lad-t, else the .seg itself), the track's
# height and radius, the selected thumb's insets from the track (top, bottom) and the end segments' (left, right), the thumb's
# radius and shadow, and the fills of the track and its buttons.
SEGMENTS = """root => [...document.querySelectorAll(root + ' .seg')].filter(s => s.getClientRects().length).map(s => {
  const t = s.querySelector(':scope>.lad-t') || s, T = t.getBoundingClientRect(), bs = [...t.querySelectorAll(':scope>button')];
  const on = t.querySelector(':scope>button:is(.on,[aria-pressed=true])') || bs[0], O = on.getBoundingClientRect(), cs = getComputedStyle(on);
  const r1 = v => Math.round(v * 10) / 10;
  return {id: s.id || s.className, h: r1(T.height), top: r1(O.top - T.top), bottom: r1(T.bottom - O.bottom),
    left: r1(bs[0].getBoundingClientRect().left - T.left), right: r1(T.right - bs[bs.length - 1].getBoundingClientRect().right),
    rTrack: parseFloat(getComputedStyle(t).borderTopLeftRadius), rThumb: parseFloat(cs.borderTopLeftRadius), shadow: cs.boxShadow,
    track: getComputedStyle(t).backgroundColor, selected: cs.backgroundColor,
    others: bs.filter(b => b !== on).map(b => getComputedStyle(b).backgroundColor)};})"""
# The ink of each box in a screenshot (base64 PNG at the device pixel ratio, boxes in the shot's CSS px): the pixels that differ
# from the box's own background - read at its left edge, at mid height in a fill, at the top corner of a ghost - each pixel row's
# and column's coverage the strongest difference over the box's strongest; the ink's vertical centre and its left and right
# edges, the partial rows and columns counted by their coverage. A fill is read 6px in from every edge (its rounded corners,
# the halves' seam), a ghost 3px in from its sides, an icon's box (ix: 0) from its own edges.
ROW_INK = """async ([b64, dpr, items]) => {const img = await createImageBitmap(new Blob([Uint8Array.from(atob(b64), ch => ch.charCodeAt(0))], {type: 'image/png'}));
  const c = document.createElement('canvas'); c.width = img.width; c.height = img.height; const x = c.getContext('2d'); x.drawImage(img, 0, 0);
  const D = x.getImageData(0, 0, c.width, c.height).data, W = c.width, out = {};
  const lum = (X, Y) => {const i = (Y * W + X) * 4; return 0.2126 * D[i] + 0.7152 * D[i + 1] + 0.0722 * D[i + 2];};
  const edges = (cov, base) => {let f = -1, la = -1; cov.forEach((v, i) => {if (v > 0.12) {if (f < 0) f = i; la = i;}});
    return f < 0 ? null : [(base + f + 1 - cov[f]) / dpr, (base + la + cov[la]) / dpr];};
  for (const it of items) {const [l, t, r, b] = it.box, iy = it.fill ? 6 : 0, ix = it.ix ?? (it.fill ? 6 : 3);
    const X0 = Math.round((l + ix) * dpr), X1 = Math.round((r - ix) * dpr), Y0 = Math.round((t + iy) * dpr), Y1 = Math.round((b - iy) * dpr);
    const bg = lum(X0, it.fill ? Math.round((Y0 + Y1) / 2) : Y0);
    let mx = 0; for (let y = Y0; y < Y1; y++) for (let xx = X0; xx < X1; xx++) mx = Math.max(mx, Math.abs(lum(xx, y) - bg));
    const rows = [], cols = new Array(X1 - X0).fill(0);
    for (let y = Y0; y < Y1; y++) {let m = 0; for (let xx = X0; xx < X1; xx++) {const v = Math.abs(lum(xx, y) - bg) / mx; m = Math.max(m, v);
      cols[xx - X0] = Math.max(cols[xx - X0], v);} rows.push(m);}
    const vy = mx < 8 ? null : edges(rows, Y0), vx = mx < 8 ? null : edges(cols, X0);
    out[it.k] = vy && vx ? {mid: (vy[0] + vy[1]) / 2, left: vx[0], right: vx[1]} : null;}
  return out;}"""

# window.__m: layout readings that leave the measured element alone.
#   label(el, box) - el's first text against box (default el): its first glyph's x, its baseline, and how far the centres of
#   its cap height ('H'), of the digits, of its own ink and of its Hangul letters lie under the box's centre (inkMetrics).
#   hit(el) - how far a press still answers el from its centre to the left, right, top and bottom (elementFromPoint, to
#   0.1px, 60px at most), so an ::after extension and a neighbour that takes part of it both count.
MEASURE = """() => {
  const asc = {};
  const ascent = el => {const c = getComputedStyle(el), key = [c.fontStyle, c.fontWeight, c.fontSize, c.fontFamily].join('|');
    if (!(key in asc)) {const s = document.createElement('span'), k = document.createElement('span'), t = document.createTextNode('H');
      s.style.cssText = 'position:absolute;left:-9999px;top:0;white-space:nowrap;line-height:normal';
      for (const p of ['fontStyle', 'fontWeight', 'fontSize', 'fontFamily']) s.style[p] = c[p];
      k.style.cssText = 'display:inline-block;width:0;height:0'; s.append(t, k); document.body.append(s);
      const r = document.createRange(); r.selectNodeContents(t);
      asc[key] = k.getBoundingClientRect().bottom - r.getClientRects()[0].top; s.remove();}
    return asc[key];};
  const first = el => {const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT); let n;
    while ((n = w.nextNode())) {const s = n.nodeValue, i = s.search(/\\S/); if (i < 0) continue;
      const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + 1); const box = r.getClientRects()[0];
      if (box && box.width) return {node: n, box, text: s.trim()};}
    return null;};
  const label = (el, box) => {const f = first(el), p = f.node.parentElement, base = f.box.top + ascent(p);
    const R = (box || el).getBoundingClientRect(), mid = R.top + R.height / 2, hangul = hangulOf(f.text);
    const under = s => {const m = inkMetrics(p, s); return base + (m.d - m.a) / 2 - mid;};
    return {text: f.text, x: f.box.left, baseline: base, cap: under('H'), digits: under('0123456789'), ink: under(f.text),
      hangul: hangul ? under(hangul) : null, top: R.top, height: R.height};};
  const hit = el => {const r = el.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    const own = (x, y) => {const n = document.elementFromPoint(x, y); return !!n && (n === el || el.contains(n));};
    const reach = (dx, dy) => {if (!own(cx, cy)) return 0; let lo = 0, hi = 60; if (own(cx + dx * hi, cy + dy * hi)) return hi;
      while (hi - lo > 0.1) {const m = (lo + hi) / 2; if (own(cx + dx * m, cy + dy * m)) lo = m; else hi = m;} return lo;};
    return {l: reach(-1, 0), r: reach(1, 0), t: reach(0, -1), b: reach(0, 1)};};
  window.__m = {label, hit};}"""
# For drawn_faces(): a scratch element off the measured ones carrying text in the font of the element sel, laid out.
FACE_SPAN = """([sel, text]) => {const c = getComputedStyle(document.querySelector(sel)), s = document.createElement('span');
  s.id = 'face-probe'; s.textContent = text; s.style.cssText = 'position:fixed;left:0;top:0;white-space:nowrap;opacity:0;pointer-events:none';
  for (const p of ['fontStyle', 'fontWeight', 'fontSize', 'fontFamily']) s.style[p] = c[p];
  document.body.append(s); return s.getBoundingClientRect().width;}"""
# The font families whose Hangul ink the handbook gives a tolerance for (docs/handbook/viewer.md §글자 가운데): the bundled
# Pretendard and Noto Sans CJK, the stack's Korean fallback - its regional faces (KR, JP, ...) carry the same Hangul glyphs.
# Another font's Hangul may be drawn further from its capitals than 0.5px (WenQuanYi Zen Hei: 0.6-1.0px lower), which no
# layout can undo, so a test holds only the cap-height centre there.
HANGUL_INK_FACES = ("Pretendard", "Noto Sans CJK")
# Interface font stacks for a screen that draws without the bundled font, as a phone's system fonts do until Pretendard has
# loaded: a Korean system family first, and a Latin family whose Hangul is whatever the system picks. Which face draws each
# depends on the machine - one without Noto Sans CJK draws both stacks' Hangul in WenQuanYi Zen Hei, which Playwright's
# dependencies bring - so a test asks drawn_faces() instead of reading the stack.
FALLBACK_FONTS = ("'Noto Sans CJK KR','WenQuanYi Zen Hei',sans-serif", "'DejaVu Sans',sans-serif")


# The fixed viewport list of the 2026-10-09 UX pass, at device scale factor 2: a mouse desktop (the wide layout) and touch
# screens reaching the phone, tablet-sheet, mid-overlay and mid-side bands (docs/handbook/viewer.md §모바일 레이아웃).
_TOUCH = {"is_mobile": True, "has_touch": True, "device_scale_factor": 2}
VIEWPORTS: dict[str, dict] = {
    "desktop 1440x900": {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 2},
    "phone 390x844": dict(_TOUCH, viewport={"width": 390, "height": 844}),
    "phone 320x720": dict(_TOUCH, viewport={"width": 320, "height": 720}),
    "tablet 768x1024": dict(_TOUCH, viewport={"width": 768, "height": 1024}),
    "tablet 1024x768": dict(_TOUCH, viewport={"width": 1024, "height": 768}),
    "fold outer 344x882": dict(_TOUCH, viewport={"width": 344, "height": 882}),
    "fold inner 673x841": dict(_TOUCH, viewport={"width": 673, "height": 841}),
    "fold inner 841x673": dict(_TOUCH, viewport={"width": 841, "height": 673}),
}


def watch_idle(context):
    """Install IDLE_WATCH in every page of context, after the init scripts added so far; settle() needs it."""
    context.add_init_script(IDLE_WATCH)


def settle(page, timeout=15000):
    """Wait until the page has settled: no short timer pending, no fetch in flight, no web font loading, no CSS
    animation or transition running, on two animation frames in a row. After it, whatever the last action set in
    motion - a debounced save, a slide, a server round trip and its redraw, a font slice for new text and the swap, the
    boot's import of PDF.js - has finished, so the next step reads the state it produced, and a check that something did not
    happen reads the page after everything that could have made it happen. A page that does not settle fails with what was
    left on the last frame checked and the number of frames there were: work that never ends, or a page that hardly drew."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout  # the module loads without Playwright

    page.evaluate("window.__limnIdle && Object.assign(window.__limnIdle, {quiet: 0, frames: 0, left: null})")
    try:
        page.wait_for_function(QUIET, timeout=timeout, polling="raf")
    except PlaywrightTimeout as exc:
        try:  # bounded, as a page that answers nothing is one of the reasons to be here
            left = page.wait_for_function(QUIET_LEFT, timeout=2000, polling=100).json_value()
        except PlaywrightTimeout:
            left = "the page answers nothing"
        raise AssertionError("not settled after %d ms: %s" % (timeout, left)) from exc


def open_details(page):
    """Hand the note to the panel with the popover's [자세히], where the rest of the composer is (the range, the assignee,
    the overlapped pin); nothing when the panel has it already."""
    if page.evaluate("isSelectionPopoverOpen()"):
        details = page.locator("#sel-pop [data-act=pop-more]")
        if page.evaluate("LAST_POINTER") == "mouse":
            details.click()
        else:
            details.tap()
        settle(page)


def until(page, js, timeout=8.0):
    """Poll expression js with page.evaluate (not wait_for_function: the page's CSP refuses a string it would evaluate), or
    call js when it is a function, until it is truthy; fails after timeout seconds. Between two tries it waits inside
    Playwright, whose route handlers run only during one of its calls: a function that reads what a handler wrote down, and
    itself asks the page nothing, still sees it come."""
    end = time.monotonic() + timeout
    while not (js() if callable(js) else page.evaluate(js)):
        if time.monotonic() > end:
            raise AssertionError("not true after %ss: %s" % (timeout, js))
        page.wait_for_timeout(50)


def hold_pin_reads(page):
    """Hold the next pin read (GET /api/pins?all=1) on page; returns the list it is put in. Later reads go on as usual."""
    page.evaluate("clearInterval(LIGHT_TIMER)")  # no poll's read is held in its place
    held = []

    def hold(route):
        if held:
            return route.fallback()
        held.append(route)

    page.route("**/api/pins?all=1", hold)
    return held


def fonts_ready(page):
    """Wait for document.fonts.ready - every web font load the page has started has finished, so its text is drawn in
    the bundled Pretendard Variable and not a fallback it shows meanwhile (docs/handbook/viewer.md §글꼴) - and return
    document.fonts.status. A test that reads text ink from a screenshot calls it right before the shot: settle() waits for
    font loads as well, and this says where the ink depends on it."""
    return page.evaluate("document.fonts.ready.then(() => document.fonts.status)")


def search_shortcut(page):
    """Send the host's native find chord to the currently focused element."""
    page.keyboard.press("Meta+f" if sys.platform == "darwin" else "Control+f")


def caret_to_start(page):
    """Move the focused text field's caret to its start using the browser host's native keys."""
    page.keyboard.press("Meta+ArrowUp" if sys.platform == "darwin" else "Control+Home")


def caret_to_end(page):
    """Move the focused text field's caret to its end using the browser host's native keys."""
    page.keyboard.press("Meta+ArrowDown" if sys.platform == "darwin" else "Control+End")


def line_to_end(page):
    """Move the focused text field's caret to the end of its line using the browser host's native keys. Bare End is that
    key on Linux only: on macOS it moves no caret in Firefox or WebKit, and inside a scroller Chromium scrolls that
    instead (issue #414)."""
    page.keyboard.press("Meta+ArrowRight" if sys.platform == "darwin" else "End")


# The editing commands below are the host's, not the viewer's: the browser runs them, so the chord is the platform's.
# A Control chord does nothing at all on macOS - the caret stays and the letters land wherever it already was - which
# is a pass only where the test wanted that place anyway. The viewer's own shortcuts stay Control: it reads
# ctrlKey || metaKey (src/limn/viewer/js/main.ts), so one chord covers both hosts there.
def undo_edit(page):
    """Undo the focused text field's last edit with the browser host's native chord."""
    page.keyboard.press("Meta+z" if sys.platform == "darwin" else "Control+z")


def redo_edit(page):
    """Redo what undo_edit took back, with the browser host's native chord."""
    page.keyboard.press("Meta+Shift+z" if sys.platform == "darwin" else "Control+Shift+z")


def copy_selection(page):
    """Copy the focused text field's selection with the browser host's native chord."""
    page.keyboard.press("Meta+c" if sys.platform == "darwin" else "Control+c")


def paste_clipboard(page):
    """Paste at the focused text field's caret with the browser host's native chord."""
    page.keyboard.press("Meta+v" if sys.platform == "darwin" else "Control+v")


def drawn_faces(page, sel, text):
    """The font families Chromium drew text with (give letters without spaces: a space is drawn in the stack's first
    family whatever draws the letters), in the font of the element sel - the browser's own record of the faces
    it shaped the glyphs from (CDP CSS.getPlatformFontsForNode), which the computed font-family (a list of wishes) and
    document.fonts (what was loaded) do not say: a family the machine lacks falls through to whatever the system picks.
    The session is left attached: detaching it resets the pointer and touch emulation of the page under test."""
    page.evaluate(FACE_SPAN, [sel, text])
    cdp = page.context.new_cdp_session(page)
    cdp.send("DOM.enable")
    cdp.send("CSS.enable")
    root = cdp.send("DOM.getDocument")["root"]["nodeId"]
    node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": "#face-probe"})["nodeId"]
    fonts = cdp.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
    page.evaluate("document.querySelector('#face-probe').remove()")
    return {re.sub(r"\s*\([^)]*\)$", "", font["familyName"]) for font in fonts}


def hangul_ink_holds(faces):
    """Whether every face of faces (drawn_faces) is one whose Hangul ink the handbook gives a tolerance for
    (HANGUL_INK_FACES); false for no face at all."""
    return bool(faces) and all(face.startswith(HANGUL_INK_FACES) for face in faces)


def off_centre(labels, hangul, tol=0.5):
    """The label readings (MEASURE's label()) that are off the ink reference (docs/handbook/viewer.md §글자 가운데): the
    cap-height centre or the digits' centre further than tol px from the box's centre - and, when hangul is true, the ink
    centre of the label's Hangul letters."""
    keys = ("cap", "digits", "hangul") if hangul else ("cap", "digits")
    return [lb for lb in labels if any(lb[key] is not None and abs(lb[key]) > tol for key in keys)]


def ime_compose(cdp, *steps):
    """An input method's composition in the focused field, one preedit after another (CDP Input.imeSetComposition):
    ime_compose(cdp, 'ㅇ', '유') leaves '유' composing, not yet committed. ime_commit then commits it, as the input method
    does when the next key ends the syllable (Input.insertText while a composition is open replaces it)."""
    for s in steps:
        cdp.send("Input.imeSetComposition", {"text": s, "selectionStart": len(s), "selectionEnd": len(s)})


def ime_commit(cdp, text):
    """The input method commits text (CDP Input.insertText): in place of the open composition, else at the caret."""
    cdp.send("Input.insertText", {"text": text})


def ime_commit_ended(cdp, *parts):
    """The input method commits the open composition the way ibus-hangul does when a key ends the syllable: it empties
    the composition, which ends it (compositionend with no data), and puts the text in as text of its own (an input not
    marked composing) - Chromium's own events in the order the real ibus-hangul gives (docs/handbook/viewer.md §조합을
    끝내는 키). Chromium stamps that input when it dispatches it, after the page's handlers of the end. Each of parts is an
    input of its own: one is ibus-hangul's syllable, more a method that commits in parts."""
    cdp.send("Input.imeSetComposition", {"text": "", "selectionStart": 0, "selectionEnd": 0})
    for text in parts:
        cdp.send("Input.insertText", {"text": text})


# The keys an input method ends a composition with, as the browser gets them from the system - what Playwright's press
# sends over CDP (an Enter's text, so its default, the new line in a text box, is the browser's own unless a handler takes
# it) - and the autorepeat of a held key (X's default: the first repeat 660 ms after the press, then one every 40 ms).
IME_KEYS = {
    "Enter": {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r", "unmodifiedText": "\r"},
    "Escape": {"key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27},
}
IME_REPEAT_DELAY, IME_REPEAT_EVERY = 0.66, 0.04


def ime_key_down(cdp, key="Enter", at=None, *, name="Process", code=None):
    """Key goes down and the input method takes it while it composes: keydown Process on that physical key (keyCode 229,
    marked composing - ibus-hangul's, docs/handbook/viewer.md §조합을 끝내는 키). at: its time (CDP's event time, seconds
    since the epoch), now if None. name and code, if given, are what the browser says instead: Android's on-screen
    keyboards give 'Unidentified' or 'Process' and no code (code=''; Chromium makes a code it does not know '' too)."""
    k = IME_KEYS[key]
    ev = {"type": "rawKeyDown", "key": name, "code": k["code"] if code is None else code, "windowsVirtualKeyCode": 229}
    cdp.send("Input.dispatchKeyEvent", ev if at is None else {**ev, "timestamp": at})


def ime_key_up(cdp, key="Enter", at=None, *, name=None, code=None):
    """That key comes up (its keyup). With name the input method's keyup the way Android's on-screen keyboards give it:
    that name ('Unidentified' or 'Process') and keyCode 229; code, if given, instead of the key's ('' for none)."""
    k = IME_KEYS[key]
    ev = {
        "type": "keyUp",
        "key": name or k["key"],
        "code": k["code"] if code is None else code,
        "windowsVirtualKeyCode": 229 if name else k["windowsVirtualKeyCode"],
    }
    cdp.send("Input.dispatchKeyEvent", ev if at is None else {**ev, "timestamp": at})


def ime_key_press(cdp, key, at=None, repeat=False, *, code=None, shift=False):
    """A keydown of key as the system gives it (IME_KEYS), stamped at (CDP's event time; now if None); with repeat, an
    autorepeat's. code, if given, instead of the key's ('' for none); shift: with Shift held (a Shift+Enter)."""
    k = {**IME_KEYS[key], **({} if code is None else {"code": code})}
    ev = {
        "type": "keyDown" if "text" in k else "rawKeyDown",
        **k,
        "autoRepeat": repeat,
        **({"modifiers": 8} if shift else {}),
    }
    cdp.send("Input.dispatchKeyEvent", ev if at is None else {**ev, "timestamp": at})


def press_marks_key(page):
    """A short press of the key that switches the pin marks (H): 40 ms by the times its two events carry, which is what the
    viewer measures. Playwright lets go of a key only after the page took the press, so on a busy machine the two are as far
    apart as the machine makes them, and past MARKS_HOLD_MS the press is a look."""
    cdp, at = page.context.new_cdp_session(page), time.time()
    key = {"key": "h", "code": "KeyH", "windowsVirtualKeyCode": 72}
    down = {"type": "keyDown", "text": "h", "unmodifiedText": "h", **key, "timestamp": at}
    cdp.send("Input.dispatchKeyEvent", down)
    cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **key, "timestamp": at + 0.04})
    cdp.detach()


# A macOS host, as far as the viewer and Chromium can tell from another one. The viewer reads the host from
# navigator.platform (IS_MAC, src/limn/viewer/js/app/state.ts): MAC_PLATFORM is the init script that makes it MacIntel. Chromium
# takes a key as macOS binds it when the key comes with the Cocoa command it is bound to there - what Playwright sends on a
# macOS host (its macEditingCommands), and what mac_press sends from any host: Home then scrolls the document instead of
# moving the caret (issues #414, #452). Only the keys the tests press; Space is bound to no command.
MAC_PLATFORM = "Object.defineProperty(navigator,'platform',{get:()=>'MacIntel'});"
MAC_KEY_COMMANDS = {
    "Home": "scrollToBeginningOfDocument",
    "End": "scrollToEndOfDocument",
    "PageUp": "scrollPageUp",
    "PageDown": "scrollPageDown",
    "ArrowUp": "moveUp",
    "ArrowDown": "moveDown",
    "ArrowLeft": "moveLeft",
    "ArrowRight": "moveRight",
    "Shift+Home": "moveToBeginningOfDocumentAndModifySelection",
}
_KEY_CODES = {"Home": 36, "End": 35, "PageUp": 33, "PageDown": 34, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39}
_KEY_CODES.update(ArrowDown=40, Space=32)
_MODIFIER_BITS = {"Alt": 1, "Control": 2, "Meta": 4, "Shift": 8}


def mac_press(cdp, combo):
    """Press combo ('Home', 'Shift+Space') through CDP session cdp as a macOS host gives it to Chromium: with the command
    it is bound to there (MAC_KEY_COMMANDS). Space types a space, as Playwright's press does."""
    *modifiers, key = combo.split("+")
    ev = {
        "key": " " if key == "Space" else key,
        "code": key,
        "windowsVirtualKeyCode": _KEY_CODES[key],
        "modifiers": sum(_MODIFIER_BITS[m] for m in modifiers),
    }
    down = {"type": "keyDown", "text": " ", "unmodifiedText": " "} if key == "Space" else {"type": "rawKeyDown"}
    if combo in MAC_KEY_COMMANDS:
        down["commands"] = [MAC_KEY_COMMANDS[combo]]
    cdp.send("Input.dispatchKeyEvent", {**down, **ev})
    cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **ev})


def clock_now():
    """A page clock for BrowserBase.open(clock=...) where only its control matters (clock_still): now, in UTC."""
    return datetime.now(ZoneInfo("UTC"))


# How far clock_still runs the page's clock on before it stops it: room for the time the call takes, as pause_at may not
# go back.
CLOCK_STILL_AHEAD_MS = 1000


def clock_still(page):
    """Stop the page's clock, installed (BrowserBase.open's clock, or page.clock.install()), CLOCK_STILL_AHEAD_MS on from
    the page's time - what falls due in that span runs, as it would on a machine that much slower: from there its timers, its
    performance.now() and its events' times - Playwright's clock stamps an event with its performance.now() when the page
    first reads the time, whatever CDP said - move only as the test runs it on (page.clock.run_for), never with the time
    the test, the driver or the machine takes. So a check that a span has not run out yet, or has, does not depend on
    real scheduling. settle() waits for the page's short timers and frames, which do not run while the clock stands: run it on
    first, or page.clock.resume() - it runs at real speed again from where it stood. Python's pause_at takes seconds
    (a datetime here): given milliseconds it went tens of thousands of years on and ran every timer the page had, once -
    also one a test set up to still be pending -, so the page's time is checked to have gone no further than the span."""
    now = page.evaluate("Date.now()")
    page.clock.pause_at(datetime.fromtimestamp((now + CLOCK_STILL_AHEAD_MS) / 1000, ZoneInfo("UTC")))
    went = page.evaluate("Date.now()") - now
    assert 0 <= went <= CLOCK_STILL_AHEAD_MS, f"the page's clock went {went} ms on, not {CLOCK_STILL_AHEAD_MS}"


# ibus-hangul ends the composition 2-4 ms after the key that ends it went down (3 ms in the round-2 ibus log), and hands
# the key on at once.
IME_END_AFTER = 0.003


def ime_end_held(page, cdp, key, *parts, name="Process", code=None, hand_on=True, commit=ime_commit_ended):
    """While the page's clock stands still (clock_still), the input method ends its composition with key as ibus-hangul
    does, and the key stays down: it goes down (ime_key_down; name and code as there), the clock runs IME_END_AFTER on,
    the input method commits parts (commit(cdp, *parts): ime_commit_ended, or ime_commit - the commit before the end, in
    Chromium's own order) and, with hand_on, hands the key on at once (code as for the key taken). No keyup."""
    ime_key_down(cdp, key, name=name, code=code)
    page.clock.run_for(round(IME_END_AFTER * 1000))
    commit(cdp, *parts)
    if hand_on:
        ime_key_press(cdp, key, code=code)


def ime_key_repeats(page, cdp, key, until, delay=IME_REPEAT_DELAY, *, since=IME_END_AFTER, code=None):
    """Key, down for `since` s already (ime_end_held's), held while the page's clock stands still (clock_still): its
    autorepeats, the first `delay` s after it went down and then one every IME_REPEAT_EVERY, the clock run on to each,
    until `until` s after it went down - what the page gets from a held key whatever time the test takes between them.
    code, if given, instead of the key's ('' for none). The clock is left at the last repeat."""
    now, t = since, delay
    while t < until:
        page.clock.run_for(round((t - now) * 1000))
        now = t
        ime_key_press(cdp, key, repeat=True, code=code)
        t += IME_REPEAT_EVERY


def ime_end_with(cdp, key, text, repeats=0):
    """The input method ends its composition with key the way ibus-hangul on Linux does: the key goes down marked
    composing (ime_key_down), the input method commits text (ime_commit_ended: compositionend, then the committed input),
    then hands the very key on as a plain keydown (isComposing false) and its keyup - with no keyup before that keydown
    (app/state.ts imeTail, docs/handbook/viewer.md §조합을 끝내는 키). One press, so like ibus-hangul's every keydown and the keyup carry the
    time the key went down (CDP's event time): the gap a busy machine leaves between the commit and the next call does not
    move the key out of app/state.ts IME_TAIL_MS. With repeats the key is held: that many autorepeats (keydown with repeat, at
    IME_REPEAT_DELAY and IME_REPEAT_EVERY - past the window) come before its keyup. The time of the press."""
    at = time.time()
    ime_key_down(cdp, key, at)
    ime_commit_ended(cdp, text)
    ime_key_press(cdp, key, at)
    last = at
    for i in range(repeats):
        last = at + IME_REPEAT_DELAY + i * IME_REPEAT_EVERY
        ime_key_press(cdp, key, last, repeat=True)
    ime_key_up(cdp, key, last + IME_REPEAT_EVERY / 2 if repeats else at)
    return at


def wait_out_double_press(page):
    """Wait until a press of the word a save just made current, or of the [되돌리기] a take-back just brought, is a press of
    its own again, not the second tap of the one before it (JUST_SAVED, LINE_UNDO_OFFERS, verdict/state-lines.ts): a test
    that saves a verdict and takes it back by the same word, or brings it back at once, goes faster than a person's two
    presses."""
    page.wait_for_function(
        "()=>![...JUST_SAVED.values(),...LINE_UNDO_OFFERS.values()].some(held=>held.until>Date.now())"
    )


def nothing_follows(page, ms=500):
    """The one bounded negative wait: settle, then let ms pass, so that an event only the browser would still send - a
    click it synthesizes after a tap, a back navigation from an overscroll swipe - has had the time to arrive before the
    test checks that it did not. No page state announces that such an event will not come, so this wait cannot be on
    state; it bounds a check that nothing happened and never stands in for the next step's precondition."""
    settle(page)
    page.wait_for_timeout(ms)


# A synthesized finger's timing (Finger): its events are stamped TOUCH_STEP s apart at least, and it rests TOUCH_REST s
# at its last point before it lifts - long enough that the browser reads a finger that stopped, not one lifted at speed.
TOUCH_STEP = 0.016
TOUCH_REST = 0.15


class Finger:
    """One finger on a touch screen, through the DevTools input domain (Input.dispatchTouchEvent on cdp, a CDP session
    left attached: detaching it resets the page's touch emulation). Every synthesized touch drag goes through it
    (docs/handbook/verification.md §불안정한 테스트).

    Each event carries its own time, TOUCH_STEP s after the one before or now, whichever is later, and up() first holds
    the finger still at its last point for TOUCH_REST s - as a person's comes to rest at the end of a box or a pull. The
    browser takes the release speed from those times: without them it takes them from when the events arrive, and a
    runner that delivered the moves at once had a finger lifted at speed, so the browser flung, and the tap that stops a
    fling is no click - the next tap on a field took no focus and its keys were lost (#401). up() returns once the
    lift's time has passed, so whatever input follows is stamped after it.

    pace is the wall time after each move: the drag's speed in real time. 0 sends the moves at once, as such a runner
    did; the stamps keep their spacing, and the viewer's own gestures take their speed from them (layout/rules-release.ts)."""

    def __init__(self, cdp, pace=TOUCH_STEP):
        """A finger on cdp's page, not yet down."""
        self.cdp, self.pace, self.at, self.xy = cdp, pace, None, None

    def _send(self, kind, gap):
        """One event of kind at the finger's point (none for touchEnd), stamped gap s after the last or now."""
        now = time.time()
        self.at = now if self.at is None else max(self.at + gap, now)
        points = [] if kind == "touchEnd" else [{"x": self.xy[0], "y": self.xy[1], "id": 0}]
        self.cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points, "timestamp": self.at})

    def down(self, x, y, hold=0.0):
        """The finger lands at (x, y); hold: s it stays still there before it moves (a still press)."""
        self.xy, self.at = (x, y), None
        self._send("touchStart", 0)
        if hold:
            time.sleep(hold)
        return self

    def move(self, x, y):
        """The finger moves to (x, y), then pace passes."""
        self.xy = (x, y)
        self._send("touchMove", TOUCH_STEP)
        time.sleep(self.pace)
        return self

    def glide(self, x, y, steps=8):
        """The finger moves to (x, y) in steps equal moves."""
        x0, y0 = self.xy
        for i in range(1, steps + 1):
            self.move(x0 + (x - x0) * i / steps, y0 + (y - y0) * i / steps)
        return self

    def up(self):
        """The finger rests at its point for TOUCH_REST s, then lifts; returns once the lift's time has passed."""
        self._send("touchMove", TOUCH_REST)
        self._send("touchEnd", TOUCH_STEP)
        time.sleep(max(0.0, self.at - time.time()))


def touch_drag(cdp, points, pace=TOUCH_STEP):
    """A one-finger drag through points, [(x, y), ...]: down at the first, a move to each of the rest, at rest, then up
    (Finger). Returns cdp."""
    finger = Finger(cdp, pace).down(*points[0])
    for x, y in points[1:]:
        finger.move(x, y)
    finger.up()
    return cdp


def touch_line(x0, y0, x1, y1, steps=8):
    """The points of a straight drag from (x0, y0) to (x1, y1) in steps equal moves, the press point first."""
    return [(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps) for i in range(steps + 1)]


def booted(n_open):
    """The JS condition that boot() has finished with at least n_open open pins: LIGHT_TIMER is set by the last
    synchronous steps after `await loadPins()` (see BrowserBase.open)."""
    return "typeof LIGHT_TIMER!=='undefined'&&LIGHT_TIMER!==null&&OPEN_ALL.length>=%d" % n_open


def chromium_executable() -> str | None:
    """The Chromium the classes launch: $LIMN_CHROMIUM, a system Chrome or Chromium, else None for Playwright's own."""
    return os.environ.get("LIMN_CHROMIUM") or shutil.which("google-chrome") or shutil.which("chromium")


def start_chromium_once() -> str:
    """Launch the Chromium the classes use, as they launch it, open a blank page and close it; return its version and
    the seconds that took. CI runs this before a part's tests (browser.yml): the first start on a fresh runner reads
    the browser's files cold (`google-chrome --version` alone has taken 20 s there, against 2 s usually), and two such
    starts at once in a part's first two classes outlasted Playwright's 180 s launch limit. Run here, the cold start is
    paid once, under its own step's limit, and a browser that cannot start fails that step by name."""
    from playwright.sync_api import sync_playwright

    began = time.monotonic()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium_executable(), args=CHROMIUM_ARGS)
        try:
            browser.new_page().goto("about:blank")
            version = browser.version
        finally:
            browser.close()
    return "Chromium %s started in %.1f s" % (version, time.monotonic() - began)


class ChromiumTestCase(unittest.TestCase):
    """A test class sharing one browser (cls.browser, driven through cls.pw) across its tests, defaulting to Chromium.
    BROWSER_ENGINE may select bundled Firefox or WebKit. A subclass that needs
    more class setup calls super().setUpClass() first and super().tearDownClass() last. Every subclass carries the
    pytest marker `browser` (pytest reads pytestmark through the class hierarchy)."""

    pytestmark = pytest.mark.browser
    BROWSER_ENGINE: Literal["chromium", "firefox", "webkit"] = "chromium"
    # Preferences a Firefox class's browser starts with (Playwright's firefox_user_prefs), say a slower smooth scroll for a
    # test that acts while one runs; none by default.
    FIREFOX_PREFS: dict[str, str | int | bool] = {}

    @classmethod
    def setUpClass(cls):
        """Start Playwright and launch the selected engine; skip the class when either is unavailable, unless
        LIMN_TEST_REQUIRE_BROWSER=1, where the error propagates."""
        super().setUpClass()
        required = os.environ.get("LIMN_TEST_REQUIRE_BROWSER") == "1"
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            if required:
                raise
            raise unittest.SkipTest("Playwright unavailable") from None
        cls.pw = sync_playwright().start()
        try:
            if cls.BROWSER_ENGINE == "chromium":
                cls.browser = cls.pw.chromium.launch(executable_path=chromium_executable(), args=CHROMIUM_ARGS)
            elif cls.BROWSER_ENGINE == "firefox" and cls.FIREFOX_PREFS:
                cls.browser = cls.pw.firefox.launch(firefox_user_prefs=cls.FIREFOX_PREFS)
            else:
                cls.browser = getattr(cls.pw, cls.BROWSER_ENGINE).launch()
            cls.browser = watching(cls.browser)
        except Exception as e:  # no bundled or system browser
            cls.pw.stop()
            if required:
                raise
            raise unittest.SkipTest("%s unavailable: %s" % (cls.BROWSER_ENGINE.capitalize(), e)) from e

    @classmethod
    def tearDownClass(cls):
        """Close the selected browser and stop Playwright."""
        cls.browser.close()
        cls.pw.stop()
        super().tearDownClass()


# The manuscript BrowserBase serves: 37 numbered lines between the preamble and \end{document}.
DEMO_TEX = (
    "\\documentclass{article}\n\\begin{document}\n"
    + "".join("Line %d of the demo manuscript.\n" % i for i in range(3, 40))
    + "\\end{document}\n"
)


class BrowserBase(ChromiumTestCase):
    """The real viewer against the in-process server (same approach as test_i18n.EnglishChrome), as the tailnet
    person WHO. /api/pick is answered with a computed pick result, since the test has no PDF or SyncTeX; a test sets
    PICK to replace fields of that answer (its quote, or a region's shape)."""

    WHO = ALICE
    PICK: dict = {}
    # The folder the run's temporary folder is made in; None: tempfile's own. tests/test_browser_base.py sets a folder
    # reached through a link, as macOS's temporary folder is.
    TMP_IN: str | None = None

    def setUp(self):
        """A fresh 37-line manuscript with a finished two-page build (blank page images), default access settings, and
        a fresh Runtime serving the viewer page built for the "Demo" paper."""
        self.tmp = tempfile.TemporaryDirectory(dir=self.TMP_IN)
        # Resolved as startup resolves --manuscript (limn.server), as helpers.Base does: a temporary folder under a link
        # (macOS's /var -> /private/var) left the pins' files on the linked path and the documents' registered paths on
        # the resolved one, so a pin owned none of its commit's lines and its comparison was the whole commit's (#431).
        root = Path(self.tmp.name).resolve()
        src = root / "ms"
        src.mkdir()
        (src / "main.tex").write_text(DEMO_TEX, encoding="utf-8")
        (root / "state").mkdir()
        config = run_config(src, src / "main.tex", root / "state", label="Demo")
        ps.APP = ApplicationFixture(
            config, ps.new_runtime(ps.serve_viewer(ps.read_viewer(), config.label, config.accent, config.ui_lang))
        )
        ps.Handler.app = ps.APP.web
        C = ps.APP.C
        reset_access()  # the access defaults and a fresh Runtime
        serve_viewer("Demo", "#2563eb", ps)
        ps.APP.set_docs(None)
        ps.APP.init_seq()
        pages = C.state / "pages-20260925100000"
        pages.mkdir()
        for i in (1, 2):
            (pages / ("page-%d.png" % i)).write_bytes(blank_png(1275, 1650))
        (C.state / "pages.cur").write_text(pages.name)
        (C.state / "built_at.txt").write_text("2026-09-25 10:00:00")
        (C.state / "head.txt").write_text("abc1234")
        self.main = C.main

    def tearDown(self):
        """Check that no reader changed a pin the run keeps (helpers.kept_lines_changed), then put the access settings
        back and remove the temporary folders."""
        try:
            self.assertEqual(kept_lines_changed(), [], "a reader changed a pin the run keeps for every reader")
        finally:
            reset_access()
            self.tmp.cleanup()

    def talk(self, raw):
        """Send one raw request to the handler (from loopback) -> (status, headers, body)."""
        return split_resp(talk_to(ps, raw))

    def route(self, route):
        """Playwright route handler: /api/pick gets a computed answer, every other viewer.test request goes to the
        handler (forward); anything else is aborted."""
        rq = route.request
        u = urlparse(rq.url)
        if u.netloc != "viewer.test":
            return route.abort()
        if u.path == "/api/pick":
            lines = tex_lines(file_in_tree(str(self.main), self.main.parent, self.main.parent / "state"))
            lad = tex_blocks.compute_levels(lines, 5, 5, ps.APP.C.envs)
            d = {
                "file": str(self.main),
                "name": "main.tex",
                "page": 1,
                "lo": lad["lo"],
                "hi": lad["hi"],
                "raw_lo": 5,
                "raw_hi": 5,
                "kind": lad["kind"],
                "via": "synctex",
                "score": 1.0,
                "warn": "",
                "n_lines": len(lines),
                "snippet": tex_blocks.snippet(lines, lad["lo"], lad["hi"]),
                "frac": [0.1, 0.1, 0.3, 0.05],
                "quote": "Line 5",
                "levels": lad["levels"],
                "default_level": lad["default_level"],
                "overlaps": [],
                "pdf_build": cur_pages(ps.APP.docs[0]).name,
            }
            d.update(self.PICK)
            if d["lo"] is not None:
                d["src_mtime"] = self.counted_in(rq)
            return route.fulfill(status=200, headers={"content-type": "application/json"}, body=json.dumps(d))
        return self.forward(route)

    def counted_in(self, rq):
        """The version of the manuscript a computed answer's lines are counted in (src_mtime), as a real pick names it. It
        comes from the handler's own answer about a line of the file, so that the server has given numbers for it."""
        doc = json.loads(rq.post_data or "{}").get("doc")
        query = urlencode({"file": str(self.main), "lo": 1, "hi": 1, **({"doc": doc} if doc else {})})
        code, _, out = self.talk(
            ("GET /api/snippet?%s HTTP/1.1\r\nHost: 127.0.0.1:18999\r\n\r\n" % query).encode("latin-1")
        )
        assert code == 200, out
        return json.loads(out)["src_mtime"]

    def forward(self, route):
        """Send one viewer.test request to the in-process handler as WHO (tailnet headers, and a same-origin Origin on a
        POST) and fulfil the route with the handler's answer."""
        route.fulfill(**self.answer(route.request))

    def answer(self, rq):
        """The in-process handler's answer to viewer.test request rq, sent as WHO (see forward), as the keyword arguments
        of route.fulfill: computed now, from the server's state now, so a test may hold it and fulfil a route later."""
        u = urlparse(rq.url)
        body = rq.post_data_buffer or b""
        h = {
            "Host": "127.0.0.1:18999",
            "Tailscale-User-Login": self.WHO["Tailscale-User-Login"],
            "Tailscale-User-Name": self.WHO["Tailscale-User-Name"],
        }
        if rq.headers.get("content-type"):
            h["Content-Type"] = rq.headers["content-type"]
        if body:
            h["Content-Length"] = str(len(body))
        if rq.method == "POST":
            h["Origin"] = "http://127.0.0.1:18999"
        raw = (
            "%s %s HTTP/1.1\r\n" % (rq.method, u.path + ("?" + u.query if u.query else ""))
            + "".join("%s: %s\r\n" % kv for kv in h.items())
            + "\r\n"
        ).encode("latin-1") + body
        code, hdrs, data = self.talk(raw)
        out = {"content-type": hdrs.get("content-type", "application/octet-stream")}
        if "content-disposition" in hdrs:  # a download's name, which the browser reads from the answer
            out["content-disposition"] = hdrs["content-disposition"]
        if "etag" in hdrs:  # a tree image's content tag, which the Markdown surface compares to see a changed file
            out["etag"] = hdrs["etag"]
        if "content-security-policy" in hdrs:  # the page's policy, reported on (helpers_csp.report_only)
            out.update(report_only(hdrs["content-security-policy"]))
        return {"status": code, "headers": out, "body": data}

    def open(self, n_open, lang="ko", init=None, test_font=False, clock=None, **device):
        """Open the viewer in a new context and return the page once boot() has finished and the page has settled: the
        pin lists (open, review, done) are loaded and polling has started, with at least n_open open pins, and the boot has
        done with PDF.js (settle). init is an optional script run before the viewer's own. test_font requests the
        fixed page-scoped Hangul face before the viewer script executes. clock, an aware datetime in a ZoneInfo zone, is
        the page's time: the context runs in that zone and its clock starts at that instant, then runs at real speed, so
        the spans the viewer times by Date.now() (a click held off after a tap, a change it made itself) still end.

        The wait is on LIGHT_TIMER, which boot() sets only after `await loadPins()`. META and the initial
        `OPEN_ALL=[]` are both set before that await, so waiting on them alone let a test act on a review or done
        pin that the viewer did not know yet (showChange() of an unknown pin does nothing, and nothing retries)."""
        options = dict(device or {"viewport": {"width": 1400, "height": 850}})
        if clock is not None:
            options["timezone_id"] = clock.tzinfo.key
        context = self.browser.new_context(**options)
        self.addCleanup(context.close)
        if clock is not None:
            # before IDLE_WATCH (watch_idle), which then wraps the clock's timers, as settle() needs
            context.clock.install(time=clock)
        if init:
            context.add_init_script(init)
        watch_idle(context)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        if test_font:
            use_test_font(page, self.route)
        else:
            page.route("**/*", self.route)
        # with the test face, the load event waits on the face: wait_test_font waits on the face itself, and says how far it got
        page.goto("http://viewer.test/?lang=%s" % lang, wait_until="domcontentloaded" if test_font else "load")
        if test_font:
            wait_test_font(page)
        page.wait_for_function(booted(n_open), timeout=20000)
        settle(page)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        return page

    def open_composer(self, page):
        """Drag a region on page 1 with the mouse and wait until the composer shows its resolved lines."""
        page.evaluate("LAST_POINTER='mouse'; pick({page:1,x0:10,y0:10,x1:200,y1:60})")
        page.wait_for_selector("#composer:not([hidden])", timeout=8000)
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo", timeout=8000)


if __name__ == "__main__":
    print(start_chromium_once())
