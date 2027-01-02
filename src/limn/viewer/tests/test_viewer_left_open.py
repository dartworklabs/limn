"""What a tab costs while it is only open: counted in frames, redraws, timers and requests over a clock that only the test
moves (docs/handbook/viewer.md §상태와 표시, docs/handbook/build-sync.md §진행 폴링).

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_left_open.py
"""

from urllib.parse import urlparse

from helpers_browser import VIEWPORTS, BrowserBase, until

# Counts what the page asks of the browser from here on: frames and timers it sets, and changes of the status line.
COUNT = """() => {
  window.__asked = {frames: 0, timers: 0, line: 0};
  const frame = window.requestAnimationFrame, timer = window.setTimeout;
  window.requestAnimationFrame = f => { __asked.frames++; return frame(f); };
  window.setTimeout = (f, ...rest) => { __asked.timers++; return timer(f, ...rest); };
  new MutationObserver(found => { __asked.line += found.length; })
    .observe($('#status'), {subtree: true, childList: true, characterData: true, attributes: true});
}"""
# The tab goes behind another one, or comes back.
SEEN = """seen => {
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => !seen});
  Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => seen ? 'visible' : 'hidden'});
  document.dispatchEvent(new Event('visibilitychange'));
}"""


class LeftOpen(BrowserBase):
    """Nobody touches the page and nothing changes on the server."""

    def setUp(self):
        """The light polls that go out."""
        super().setUp()
        self.polls = 0

    def route(self, route):
        """Count the light polls."""
        self.polls += urlparse(route.request.url).path == "/api/meta" and "light=1" in route.request.url
        return super().route(route)

    def view(self, **device):
        """The viewer on a stopped clock, its polling at rest and its first half minute over."""
        page = self.open(0, **device)
        until(page, "LIGHT_INFLIGHT===null&&BUILD.inflight===null")
        page.clock.install()
        page.evaluate("clearTimeout(LIGHT_TIMER);pollLightLater()")
        self.sit(page, 30)
        page.evaluate(COUNT)
        self.polls = 0
        return page

    def sit(self, page, seconds):
        """So many seconds go by, each poll answered before the clock goes on."""
        for _ in range(seconds):
            page.clock.run_for(1000)
            until(page, "LIGHT_INFLIGHT===null&&BUILD.inflight===null")

    def test_a_poll_that_finds_nothing_new_draws_nothing(self):
        """A minute of polls: the status line is not written and no frame is asked for."""
        page = self.view()
        self.sit(page, 60)
        self.assertGreaterEqual(self.polls, 9)
        asked = page.evaluate("__asked")
        self.assertEqual((asked["frames"], asked["line"]), (0, 0), asked)

    def test_a_poll_that_finds_the_same_chips_draws_nothing_and_a_new_reason_is_said(self):
        """The manuscript is newer than its PDF and main sync is blocked: the same said again writes nothing, and another
        reason is on the line of a phone, which has no chips."""
        page = self.view(**VIEWPORTS["phone 390x844"])
        same = "updateStaleBadge({stale_build:true,src_age_s:120});updateSyncBadge({state:'blocked',reason:'%s'})"
        line = "$('#status .st-tx').textContent"
        page.evaluate("LINE.splice(0)")  # the hints of a first visit, which stand before the chips' states
        page.evaluate(same % "dirty")
        until(page, line + ".includes(translate(SYNC_REASON.dirty))")
        page.evaluate("__asked.line=0")
        page.evaluate(same % "dirty")
        self.assertEqual(page.evaluate("Promise.resolve().then(()=>__asked.line)"), 0)
        page.evaluate(same % "not_git")
        until(page, line + ".includes(translate(SYNC_REASON.not_git))")

    def test_a_hidden_tab_sets_no_timer_and_polls_at_the_same_pace_once_it_is_seen(self):
        """Ten minutes behind another tab set at most the turn that finds the tab hidden; back in front, the page asks at
        once and then every five seconds, however often it was hidden and shown."""
        page = self.view()
        page.evaluate(SEEN, False)
        self.sit(page, 600)
        self.assertEqual(self.polls, 0)
        self.assertLessEqual(page.evaluate("__asked.timers"), 1)
        for seen in (True, False, True, False, True):
            page.evaluate(SEEN, seen)
        until(page, "LIGHT_INFLIGHT===null")
        first = self.polls
        self.assertGreaterEqual(first, 1)
        self.sit(page, 60)
        self.assertTrue(10 <= self.polls - first <= 12, self.polls - first)
