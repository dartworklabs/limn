"""What the tool bar's buttons draw and answer, in each bundled engine (docs/handbook/viewer.md §패널 정리).

Two of its rules met another rule and lost: the bar gives every icon button a transparent box with a face drawn in ::before,
so the default action's fill was gone while its white icon stayed (white on white once the manuscript was newer than the
PDF); and the phone's buttons clipped what stands past them with overflow-clip-margin, which WebKit does not know, so a
44px target answered 28px and half of the pin count was cut away.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_bar_faces.py
"""

import json

from limn.pins.lifecycle.rules import CloseRequest
from limn.security.access import LOCAL_ACTOR

from helpers import add_pin, ps
from helpers_access import ALICE, actor
from helpers_authority import post_authority
from helpers_browser import BrowserBase, settle

DESKTOP = {"viewport": {"width": 1440, "height": 900}}
PHONES = ({"width": 390, "height": 844}, {"width": 320, "height": 720})
# The contrast of the button's icon with the face painted behind it (its ::before over the bar), as sRGB pixels; a button
# that cannot be pressed is drawn through its opacity.
ICON_CONTRAST = """() => {
  const button = document.querySelector('#btn-rebuild'), g = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const over = [];
  for (let e = button; e; e = e.parentElement) over.unshift(getComputedStyle(e).backgroundColor);
  over.push(getComputedStyle(button, '::before').backgroundColor);
  const read = () => [...g.getImageData(0, 0, 1, 1).data].slice(0, 3);
  const paint = c => {g.fillStyle = c; g.fillRect(0, 0, 1, 1);};
  const light = rgb => {const [r, b, l] = rgb.map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * b + .0722 * l;};
  over.slice(0, -1).forEach(paint);
  const bar = read(), seen = rgb => rgb.map((v, n) => bar[n] + (v - bar[n]) * getComputedStyle(button).opacity);
  paint(over.at(-1));
  const behind = light(seen(read()));
  paint(getComputedStyle(button.querySelector('svg')).color);
  const icon = light(seen(read()));
  return (Math.max(icon, behind) + .05) / (Math.min(icon, behind) + .05);}"""
# Each button of the folded bar: how many pixels of its middle column answer it.
HIT_HEIGHTS = """() => Object.fromEntries([...document.querySelectorAll('#bar1 button')].filter(b => b.checkVisibility()).map(b => {
  const r = b.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
  const own = y => {const e = document.elementFromPoint(x, y); return !!e && b.contains(e);};
  let up = 0, down = 0;
  while (up < 60 && own(y - up - 1)) up++;
  while (down < 60 && own(y + down)) down++;
  return [b.id, up + down];}))"""
# The ancestors (up to the bar) whose own clipping cuts the pin button's counts, with how far past them each count stands.
CUT_COUNTS = """() => ['#side-n', '#side-rv'].flatMap(s => {
  const n = document.querySelector(s), r = n.getBoundingClientRect(), out = [];
  if (!n.checkVisibility()) return [s + ' is not shown'];
  for (let e = n.parentElement; e.id !== 'bar1'; e = e.parentElement) {
    const c = getComputedStyle(e), b = e.getBoundingClientRect();
    const margin = CSS.supports('overflow-clip-margin', '1px') ? parseFloat(c.overflowClipMargin) || 0 : 0;
    const past = (axis, over) => {const m = axis === 'clip' ? margin : 0; return axis !== 'visible' && over > m + .5;};
    if (past(c.overflowX, Math.max(b.left - r.left, r.right - b.right)) || past(c.overflowY, Math.max(b.top - r.top, r.bottom - b.bottom)))
      out.push(s + ' is cut by ' + (e.id || e.className));
  }
  return out;})"""


class BarFaces:
    """The bar's faces, hit areas and counts; the class that mixes this in names the engine."""

    def test_the_rebuild_icon_reads_on_its_face_when_the_manuscript_is_newer(self):
        """1440 x 900, light and dark: the icon keeps 3:1 with its face at rest, while a build runs, under the mouse, and
        once the PDF is new."""
        for scheme in ("light", "dark"):
            with self.subTest(scheme=scheme):
                prefs = json.dumps(json.dumps({"theme": scheme}))
                page = self.open(0, init="localStorage.setItem('pinPrefs',%s)" % prefs, **DESKTOP)
                self.assertEqual(page.evaluate("document.documentElement.dataset.theme"), scheme)
                page.evaluate("updateStaleBadge({stale_build:true,src_age_s:120})")
                settle(page)
                self.assertGreaterEqual(page.evaluate(ICON_CONTRAST), 3, "at rest")
                page.evaluate("document.querySelector('#btn-rebuild').ariaDisabled='true'")
                settle(page)
                self.assertGreaterEqual(page.evaluate(ICON_CONTRAST), 3, "while a build runs")
                page.evaluate("document.querySelector('#btn-rebuild').ariaDisabled=null")
                page.hover("#btn-rebuild")
                settle(page)
                self.assertGreaterEqual(page.evaluate(ICON_CONTRAST), 3, "under the mouse")
                page.evaluate("updateStaleBadge({stale_build:false})")
                settle(page)
                self.assertGreaterEqual(page.evaluate(ICON_CONTRAST), 3, "once the PDF is new again")

    def test_a_phone_bar_button_answers_44px_and_shows_its_whole_counts(self):
        """Touch, the sheet folded, one open pin and one waiting for review: every button's column answers 44px, and
        nothing clips the pin button's two counts."""
        for lo, note in ((4, "open"), (20, "review")):
            pin = add_pin(
                {
                    "file": str(self.main),
                    "lo": lo,
                    "hi": lo + 1,
                    "page": 1,
                    "note": note,
                    "frac": [0.2, 0.3, 0.4, 0.04],
                },
                actor(ALICE),
            )
        review, store = pin.record["id"], ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.close_pin(
            review, post_authority(store, dict(LOCAL_ACTOR), "close", review), CloseRequest(reply="done")
        )
        for viewport in PHONES:
            with self.subTest(width=viewport["width"]):
                page = self.open(1, viewport=viewport, has_touch=True)
                page.evaluate("setSide(false)")
                settle(page)
                heights = page.evaluate(HIT_HEIGHTS)
                self.assertIn("btn-side", heights)
                short = {k: v for k, v in heights.items() if v < 44}
                self.assertEqual((short, page.evaluate(CUT_COUNTS)), ({}, []))


class ChromiumBarFaces(BarFaces, BrowserBase):
    """The bar in Chromium."""

    def test_the_rebuild_icon_reads_while_a_finger_is_on_it(self):
        """A wide screen without a mouse: pressed, the icon keeps 3:1 with its face."""
        page = self.open(0, has_touch=True, is_mobile=True, **DESKTOP)
        page.evaluate("updateStaleBadge({stale_build:true,src_age_s:120})")
        self.assertFalse(page.evaluate("matchMedia('(hover:hover)').matches"))
        session = page.context.new_cdp_session(page)
        for domain in ("DOM", "CSS"):
            session.send(domain + ".enable")
        root = session.send("DOM.getDocument")["root"]["nodeId"]
        button = session.send("DOM.querySelector", {"nodeId": root, "selector": "#btn-rebuild"})["nodeId"]
        session.send("CSS.forcePseudoState", {"nodeId": button, "forcedPseudoClasses": ["active"]})
        settle(page)
        self.assertGreaterEqual(page.evaluate(ICON_CONTRAST), 3)


class WebKitBarFaces(BarFaces, BrowserBase):
    """The bar in Playwright's bundled desktop WebKit with touch emulation, without claiming a physical iPhone."""

    BROWSER_ENGINE = "webkit"


class FirefoxBarFaces(BarFaces, BrowserBase):
    """The bar in Playwright's bundled Firefox."""

    BROWSER_ENGINE = "firefox"
