"""Confirming several pins awaiting review from their result rows (ADR-0035, docs/handbook/viewer.md §스레드와 검토).

The review section's [골라서 확인] turns its cards into result rows; a person ticks the rows whose result they have read
and [N건 확인] confirms them together, each with the done_at its row showed when it was ticked, through the one-pin route
after one undo row. ReviewPickFlows drives that in the real viewer against the in-process server as a person (Alice);
ReviewPickLayout measures the rows and the head's pick line against the design system on the four device classes;
ReviewPickOutcome runs the pure outcome and banner functions under node.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_review_pick.py
"""

import json
import os
import re
import shutil
import subprocess
import unittest
from datetime import datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from limn.pins.lifecycle import input as lifecycle_input
from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.listing.projection import pin_state
from limn.security.access import LOCAL_ACTOR

import helpers_js
from helpers import (
    JS_OFFLINE_STUBS,
    add_pin,
    edit_stored,
    extract_js_fn,
    find_record,
    js_i18n,
    js_request_api,
    js_seam_wired,
    ps,
    run_node,
)
from helpers_access import ALICE, actor
from helpers_authority import post_authority
from helpers_browser import MEASURE, BrowserBase, fonts_ready, settle

A = actor(ALICE)
TOL = 0.5  # how far two edges or centres the design system lines up may differ, in CSS px
UNDO = "되돌리기"
# Records the viewer's POST /api/pins/<id>/confirm requests in window.CONFIRMS as {id, body, keepalive}, as they start.
RECORD_CONFIRMS = (
    "(()=>{window.CONFIRMS=[];const f=window.fetch;window.fetch=function(u,o){"
    "const m=/\\/api\\/pins\\/(\\d+)\\/confirm/.exec(String(u));"
    "if(m)window.CONFIRMS.push({id:+m[1],body:o&&o.body?JSON.parse(o.body):null,keepalive:!!(o&&o.keepalive)});"
    "return f.call(this,u,o);};})()"
)
# First-visit hints seen before the viewer boots, so no coach banner stands over the list.
SEEN = "try{localStorage.setItem('pinPrefs',%s);}catch(e){}" % json.dumps(
    json.dumps({"coach": {"touch": 1, "mouse": 1, "sel": 1, "side": 1}})
)
# The device classes a screen change is shown on (docs/handbook/workflow.md §화면 변경은 PoC를 먼저 보인다).
DEVICES = {
    "desktop": {"viewport": {"width": 1440, "height": 900}},
    "desktop-mid": {"viewport": {"width": 1024, "height": 768}},
    "tablet": {"viewport": {"width": 768, "height": 1024}, "is_mobile": True, "has_touch": True},
    "fold": {"viewport": {"width": 673, "height": 841}, "is_mobile": True, "has_touch": True},
    "phone": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
}


class ReviewPickBase(BrowserBase):
    """Five of Alice's pins an agent closed: three with a reply (one with a reference), one with changed lines only, and
    one with nothing said - whose row has no result. A confirm to a pin in self.unreached is aborted, as a request that
    never reached the server."""

    def setUp(self):
        """The five pins awaiting review, and the viewer's identity Alice in the people directory."""
        super().setUp()
        ps.APP.people_directory.record(A)
        self.unreached, self.held, self.holding, self.hold_reads = set(), set(), [], False
        made = []
        for lo, note in ((4, "alpha"), (11, "beta"), (18, "gamma"), (25, "delta"), (30, "epsilon")):
            made.append(add_pin({"file": str(self.main), "lo": lo, "hi": lo, "page": 1, "note": note}, A).record["id"])
        self.p1, self.p2, self.p3, self.p4, self.bare = made
        self.close(self.p1, reply="alpha fixed", ref="PR #9")
        self.close(self.p2, reply="beta fixed")
        self.close(self.p3, changes=(lifecycle_input.CloseChange(str(self.main.resolve()), 18, 19).record(),))
        self.close(self.p4, reply="delta fixed")
        self.close(self.bare)

    def close(self, pid, **request):
        """Close pin pid as the agent would (it then awaits review), with request's reply, ref and changes."""
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.close_pin(
            pid, post_authority(store, dict(LOCAL_ACTOR), "close", pid), CloseRequest(**request)
        )

    def route(self, route):
        """BrowserBase's routing, except that a confirm of a pin in self.unreached is aborted (no answer), and one in
        self.held - or, while self.hold_reads, any read of the pin list - is never answered (kept in self.holding), as a
        network that holds a request."""
        m = re.fullmatch(r"/api/pins/(\d+)/confirm", urlparse(route.request.url).path)
        if m and int(m.group(1)) in self.unreached:
            return route.abort()
        if m and int(m.group(1)) in self.held:
            self.holding.append(route)
            return None
        if self.hold_reads and urlparse(route.request.url).path == "/api/pins":
            self.holding.append(route)
            return None
        return super().route(route)

    def state(self, pid):
        """Pin pid's state on the server."""
        return pin_state(find_record(ps.APP.snapshot_pins(), pid))

    def done_at(self, pid):
        """The done_at of pin pid's close on the server."""
        return find_record(ps.APP.snapshot_pins(), pid)["done_at"]

    def close_fields(self, pid):
        """The confirm request names the shown close event, even if later thread entries exist."""
        record = find_record(ps.APP.snapshot_pins(), pid)
        event = next(item for item in reversed(record["thread"]) if item.get("ev") == "close")
        return {"done_at": record["done_at"], "close_id": event["id"]}

    def review_page(self, clock=None, **device):
        """The viewer as Alice with the pin panel and the review section open, recording its confirms (RECORD_CONFIRMS);
        clock, an aware datetime, puts the page on Playwright's clock from that instant (BrowserBase.open)."""
        page = self.open(0, init=SEEN + RECORD_CONFIRMS, clock=clock, **(device or DEVICES["desktop"]))
        page.evaluate("setSide(true); selectSection('review'); drawPins()")
        if page.is_visible("#sheet-tabs"):
            page.click("#sheet-tabs [data-sec=review]")
        settle(page)
        return page

    def pick(self, page):
        """Press [골라서 확인] and wait for the pick line."""
        page.click("#review-pick")
        page.wait_for_selector("#rv-bar:not([hidden])")
        settle(page)

    def tick(self, page, *pids):
        """Tick (or clear) the rows of pids by pressing their boxes' labels - the press area, which on touch reaches 44px
        round the box over it (.hit)."""
        for pid in pids:
            page.click('#review-pins label.rv-ck:has(input[data-pick="%d"])' % pid)
        settle(page)

    def ticked(self, page):
        """The ids of the ticked rows as drawn."""
        return page.evaluate("[...document.querySelectorAll('#review-pins .rv-row.on')].map(r=>+r.dataset.id)")

    def send_now(self, page):
        """Close the undo row of [N건 확인] with its [x], which sends at once."""
        page.click(".nt:has-text('%s') [data-act=notice-x]" % UNDO)


class SharedChangeReview(ReviewPickBase):
    """Read the diff of a real commit shared by two requests, with an unrelated edit in the same file."""

    def shared(self, replacement="The shaded route stayed cooler.", *, second=True):
        """Commit a one-line replacement and close two requests against that exact replacement."""
        if not shutil.which("git"):
            self.skipTest("git unavailable")

        def git(*args):
            """Run Git only on this test's manuscript."""
            return subprocess.check_output(["git", *args], cwd=self.main.parent, text=True).strip()

        git("init", "-q")
        git("config", "user.name", "Alice")
        git("config", "user.email", "alice@example.com")
        lines = [f"A paragraph {i}." for i in range(32)]
        lines[3] = "The shaded route was cool."
        self.main.write_text("\n".join(lines) + "\n", encoding="utf-8")
        git("add", self.main.name)
        git("commit", "-qm", "First")
        if replacement is None:
            del lines[3]
        else:
            lines[3] = replacement
        if second:
            lines[18] = "Another change."
        self.main.write_text("\n".join(lines) + "\n", encoding="utf-8")
        git("commit", "-qam", "Rewrite the route")
        change = lifecycle_input.CloseChange(str(self.main.resolve()), 4, 4).record()
        ref = git("rev-parse", "HEAD")[:8]
        store = ps.APP.pin_lifecycle.context().store
        for pid in (self.p1, self.p2):
            ps.APP.pin_lifecycle.reopen_pin(pid, post_authority(store, dict(LOCAL_ACTOR), "reopen", pid))
            self.close(pid, reply="Reworded.", ref=ref, changes=(change,))

    def test_group_displays_the_actual_change_once_then_picks_each_close_for_undo(self):
        """Grouping neither confirms nor preselects. Each checkbox, the keyboard and undo still work."""
        self.shared()
        page = self.review_page()
        self.pick(page)
        box = page.locator("input[data-review-group]")
        box.wait_for(state="attached", timeout=4500)
        self.assertEqual(page.locator(".rv-patch").count(), 1)
        shared = page.inner_text(".rv-group")
        for text in ("alpha", "beta", "was cool.", "stayed cooler."):
            self.assertIn(text, shared)
        self.assertNotIn("Another change.", shared)
        self.assertEqual(self.ticked(page), [])
        box.focus()
        page.keyboard.press("Space")
        self.assertTrue(box.evaluate("b=>document.activeElement===b"))
        self.assertCountEqual(self.ticked(page), [self.p1, self.p2])
        self.tick(page, self.p1)
        self.assertTrue(box.evaluate("b=>b.indeterminate"))
        page.locator(".rv-shared label").click()
        page.click("#rv-go")
        page.click("#review-pins .nt-act")
        self.assertCountEqual(self.ticked(page), [self.p1, self.p2])
        self.assertEqual(page.evaluate("window.CONFIRMS"), [])

    def test_sensitive_edit_is_shown_but_cannot_be_picked_in_bulk(self):
        """The only hunk in the commit is a numerical edit. The phone still offers individual review."""
        self.shared("It was cooler by 3 degrees.", second=False)
        page = self.review_page(**DEVICES["phone"])
        self.pick(page)
        page.wait_for_selector(".rv-patch", timeout=4500)
        self.assertIn("3 degrees", page.inner_text(".rv-patch"))
        self.assertEqual(page.locator("[data-review-group]").count(), 0)
        page.click("#rv-bar label")
        self.assertCountEqual(self.ticked(page), [self.p3, self.p4])
        self.tick(page, self.p1)
        self.assertCountEqual(self.ticked(page), [self.p1, self.p3, self.p4])

    def test_negation_without_figures_still_needs_individual_review(self):
        self.shared("그늘의 기온이 같지 않았다.")
        page = self.review_page()
        self.pick(page)
        page.wait_for_selector(".rv-patch", timeout=4500)
        self.assertEqual(page.locator("[data-review-group]").count(), 0)
        page.click("#rv-bar label")
        self.assertCountEqual(self.ticked(page), [self.p3, self.p4])

    def test_deletion_has_no_new_location_to_group(self):
        """An exact shared reference and range alone do not turn a deletion into a verified replacement."""
        self.shared(None, second=False)
        page = self.review_page()
        self.pick(page)
        page.wait_for_selector(".rv-separate:has-text('개별 선택')", timeout=4500)
        self.assertEqual(page.locator("[data-review-group],.rv-patch").count(), 0)
        page.click("#rv-bar label")
        self.assertCountEqual(self.ticked(page), [self.p3, self.p4])

    def test_a_late_diff_cannot_enable_a_new_pick(self):
        """End one pick, then let its verified answer arrive after another pick failed to verify the same group."""
        self.shared()
        page = self.review_page()
        held = []
        page.route("**/api/revision-diff?*", lambda route: held.append(route))
        with page.expect_request("**/api/revision-diff?*"):
            self.pick(page)
        page.click("#review-pick")
        with page.expect_request("**/api/revision-diff?*"):
            self.pick(page)
        held[1].abort()
        page.wait_for_selector(".rv-separate:has-text('개별 선택')", timeout=4500)
        held[0].fulfill(**self.answer(held[0].request))
        settle(page)
        self.assertEqual(page.locator("[data-review-group],.rv-patch").count(), 0)
        self.assertEqual(page.evaluate("window.CONFIRMS"), [])

    def test_a_new_close_cannot_reuse_a_verified_group(self):
        """Even identical coordinates do not group after a newer close replaces a checked version."""
        self.shared()
        page = self.review_page()
        self.pick(page)
        page.wait_for_selector(".rv-patch", timeout=4500)
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.reopen_pin(self.p1, post_authority(store, dict(LOCAL_ACTOR), "reopen", self.p1))
        self.close(self.p1, reply="Addressed a different request")
        page.evaluate("loadPins()")
        page.wait_for_selector(".rv-group", state="detached", timeout=4000)
        self.assertEqual(self.ticked(page), [])


class ReviewPickFlows(ReviewPickBase):
    """Picking, confirming, undoing, the refusals and the retry, the keyboard alone and a redraw, in the real viewer."""

    def test_rows_show_each_result_and_a_pin_closed_without_one_cannot_be_ticked(self):
        """Every review pin is a row: the explanation, its reference and changed lines are on it; the pin closed with nothing
        said has its box disabled and offers [카드에서 확인]. Each box is described by its own explanation. [모두 고르기]
        counts the four rows with a result, [확인] waits for a tick, and the head's toggle keeps its name, pressed."""
        page = self.review_page()
        self.pick(page)
        rows = page.evaluate(
            """() => [...document.querySelectorAll('#review-pins .rv-row')].map(r => {const box = r.querySelector('input');
              return {id: +r.dataset.id, text: r.innerText, disabled: box.disabled,
                described: document.getElementById(box.getAttribute('aria-describedby')) === r.querySelector('.rv-ans')};})"""
        )
        by = {r["id"]: r for r in rows}
        self.assertEqual(sorted(by), sorted([self.p1, self.p2, self.p3, self.p4, self.bare]))
        self.assertIn("alpha fixed", by[self.p1]["text"])
        self.assertIn("PR #9", by[self.p1]["text"])
        self.assertIn("바뀐 줄 L18-L19", by[self.p3]["text"])
        self.assertIn("설명 없음", by[self.p3]["text"])
        self.assertIn("설명 없이 닫힘", by[self.bare]["text"])
        self.assertIn("카드에서 확인", by[self.bare]["text"])
        self.assertEqual([r["id"] for r in rows if r["disabled"]], [self.bare])
        self.assertTrue(all(r["described"] for r in rows))
        self.assertIn("모두 고르기 (4)", page.inner_text("#rv-bar"))
        self.assertTrue(page.is_disabled("#rv-go"))
        self.assertEqual(page.get_attribute("#review-pick", "aria-pressed"), "true")
        self.assertEqual(page.inner_text("#review-pick").strip(), "골라서 확인")

    def test_the_head_button_needs_two_listed_pins_and_a_person_who_may_confirm(self):
        """[골라서 확인] is there for a person who may confirm while two or more pins are listed. A viewer-only person has
        none, and a pick ends (cards again) when the list falls to one pin."""
        page = self.review_page()
        self.assertTrue(page.is_visible("#review-pick"))
        page.evaluate("META.me.role=ROLE.VIEWER; drawPins()")
        self.assertFalse(page.is_visible("#review-pick"))
        page.evaluate("META.me.role=ROLE.EDITOR; drawPins()")
        self.pick(page)
        store = ps.APP.pin_lifecycle.context().store
        for pid in (self.p2, self.p3, self.p4, self.bare):
            ps.APP.pin_lifecycle.confirm_pin(pid, post_authority(store, A, "confirm", pid))
        page.evaluate("loadPins()")
        page.wait_for_selector('#review-pins .pin.card[data-id="%d"]' % self.p1)
        self.assertFalse(page.is_visible("#review-pick"))
        self.assertFalse(page.is_visible("#rv-bar"))
        self.assertEqual(page.evaluate("REVIEW_PICK"), None)

    def test_leaving_the_review_tab_ends_the_pick(self):
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1)
        page.click("#sheet-tabs [data-sec=open]")
        settle(page)
        self.assertEqual(page.evaluate("[REVIEW_PICK, SECTION_OPEN.review]"), [None, False])
        self.assertFalse(page.is_visible("#rv-bar"))
        page.click("#sheet-tabs [data-sec=review]")
        self.pick(page)
        self.assertEqual(page.evaluate("[SECTION_OPEN.review, REVIEW_PICK.size]"), [True, 0])
        self.assertEqual(page.locator("#review-pins .rv-row").count(), 5)

    def test_pick_all_ticks_every_row_with_a_result_and_a_partial_pick_shows_half_ticked(self):
        """[모두 고르기] ticks the four rows with a result, not the one without; clearing one leaves it half ticked, and
        pressing it then ticks them all again. The count and [N건 확인] follow."""
        page = self.review_page()
        self.pick(page)
        page.click("label.rv-all")
        settle(page)
        self.assertCountEqual(self.ticked(page), [self.p1, self.p2, self.p3, self.p4])
        self.assertEqual(page.inner_text("#rv-go").strip(), "4건 확인")
        self.assertEqual(page.evaluate("[$('#rv-all').checked,$('#rv-all').indeterminate]"), [True, False])
        self.tick(page, self.p2)
        self.assertEqual(page.evaluate("[$('#rv-all').checked,$('#rv-all').indeterminate]"), [False, True])
        self.assertEqual(page.inner_text("#rv-go").strip(), "3건 확인")
        page.click("label.rv-all")
        settle(page)
        self.assertCountEqual(self.ticked(page), [self.p1, self.p2, self.p3, self.p4])

    def test_confirm_waits_for_its_undo_then_sends_each_ticked_pin_with_the_close_its_row_showed(self):
        """[N건 확인] takes the ticked rows off at once and the rest stay picking; one undo row stands at the section's top,
        in view under its head, and takes the focus; nothing is sent while it stands. When it goes, each ticked pin gets
        one confirm with the done_at its row showed, kept alive, and both are done, confirmed by Alice; the rest still
        await review."""
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        page.click("#rv-go")
        page.wait_for_selector(".nt:has-text('핀 2건 확인')")
        self.assertTrue(page.evaluate("document.activeElement.matches('.nt .nt-act')"))
        self.assertEqual(page.evaluate("REVIEW_PICK&&REVIEW_PICK.size"), 0)
        self.assertEqual(page.locator("#review-pins .rv-row").count(), 3)
        shown = page.evaluate(
            """() => {const n = document.querySelector('#review-pins .nt').getBoundingClientRect(),
              h = document.querySelector('#sec-review>.sec-head').getBoundingClientRect(),
              s = document.querySelector('#list').getBoundingClientRect();
              return n.top >= h.bottom - 0.5 && n.bottom <= s.bottom + 0.5;}"""
        )
        self.assertTrue(shown, "the undo row is in view, under the section's head")
        self.assertEqual(page.evaluate("CONFIRMS"), [])
        self.send_now(page)
        page.wait_for_function("CONFIRMS.length===2")
        sent = page.evaluate("CONFIRMS")
        self.assertCountEqual([c["id"] for c in sent], [self.p1, self.p2])
        for c in sent:
            with self.subTest(pin=c["id"]):
                self.assertEqual(c["body"], self.close_fields(c["id"]))
                self.assertTrue(c["keepalive"])
        page.wait_for_function(
            "CONFIRMING.size===0&&DONE_ALL.filter(p=>[%d,%d].includes(p.id)).length===2" % (self.p1, self.p2)
        )
        for pid in (self.p1, self.p2):
            record = find_record(ps.APP.snapshot_pins(), pid)
            self.assertEqual((pin_state(record), record["confirmed_by"]["login"]), ("done", A["login"]))
        self.assertEqual([self.state(p) for p in (self.p3, self.p4, self.bare)], ["review"] * 3)

    def test_its_undo_sends_nothing_and_brings_back_the_rows_with_their_ticks(self):
        """[되돌리기] on the undo row sends nothing: the pins come back as ticked rows of a pick, the focus on [N건 확인]."""
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        page.click("#rv-go")
        page.click(".nt:has-text('%s') [data-act=notice-act]" % UNDO)
        page.wait_for_selector("#rv-bar:not([hidden])")
        settle(page)
        self.assertCountEqual(self.ticked(page), [self.p1, self.p2])
        self.assertEqual(page.evaluate("document.activeElement.id"), "rv-go")
        self.assertEqual(page.evaluate("[CONFIRMS.length,DEFERRED.size,CONFIRMING.size]"), [0, 0, 0])
        self.assertEqual([self.state(p) for p in (self.p1, self.p2)], ["review", "review"])

    def test_its_undo_joins_the_ticks_of_a_pick_made_meanwhile(self):
        """Ticks made while the undo row stands stay when it is used: the pins it brings back join them, so [N건 확인]
        then confirms both - it never swaps a new pick for the one just taken back."""
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        page.click("#rv-go")
        self.tick(page, self.p3)
        page.click(".nt:has-text('%s') [data-act=notice-act]" % UNDO)
        page.wait_for_selector('#review-pins .rv-row[data-id="%d"]' % self.p1)
        settle(page)
        self.assertCountEqual(self.ticked(page), [self.p1, self.p2, self.p3])
        self.assertEqual(page.inner_text("#rv-go").strip(), "3건 확인")
        self.assertEqual(page.evaluate("CONFIRMS.length"), 0)

    def test_a_row_without_a_result_leads_to_its_card(self):
        """[카드에서 확인] on the row of a pin closed with nothing said ends the pick and puts the focus on that pin's [확인]
        in its card - on a phone, whose cards are folded, the card unfolded and in view."""
        page = self.review_page(**DEVICES["phone"])
        self.pick(page)
        page.click('#review-pins .rv-row[data-id="%d"] [data-act=rv-card]' % self.bare)
        settle(page)
        self.assertEqual(page.evaluate("REVIEW_PICK"), None)
        got = page.evaluate(
            """id => {const a = document.activeElement, r = a.getBoundingClientRect(),
              s = document.querySelector('#right').getBoundingClientRect();
              return [a.matches('.pin[data-id="' + id + '"] [data-act=confirm]'),
                r.height > 0 && r.top >= s.top && r.bottom <= s.bottom];}""",
            self.bare,
        )
        self.assertEqual(got, [True, True])

    def test_the_undo_row_shows_after_a_confirm_from_far_down_a_long_list(self):
        """[N건 확인] pressed in the stuck head with the list read far down (a phone, thirteen rows): the undo row - the
        section's first - is brought into view under the head, so its six seconds are not spent out of sight."""
        for lo in range(5, 37, 4):
            pid = add_pin({"file": str(self.main), "lo": lo, "hi": lo, "page": 1, "note": "more %d" % lo}, A).record[
                "id"
            ]
            self.close(pid, reply="fixed %d" % lo)
        page = self.review_page(**DEVICES["phone"])
        self.pick(page)
        last = page.evaluate("+[...document.querySelectorAll('#review-pins .rv-row')].pop().dataset.id")
        self.tick(page, last)
        page.evaluate("document.querySelector('#right').scrollTop = 1e6")
        settle(page)
        page.click("#rv-go")
        page.wait_for_selector(".nt:has-text('핀 1건 확인')")
        settle(page)
        shown = page.evaluate(
            """() => {const n = document.querySelector('#review-pins .nt').getBoundingClientRect(),
              h = document.querySelector('#sec-review>.sec-head').getBoundingClientRect(),
              s = document.querySelector('#right').getBoundingClientRect();
              return [n.top >= h.bottom - 0.5, n.bottom <= s.bottom + 0.5];}"""
        )
        self.assertEqual(shown, [True, True])

    def test_a_pin_closed_again_or_reopened_after_its_row_was_ticked_is_left_and_the_banner_says_why(self):
        """A row ticked, then its pin closed again by the agent (another done_at) or reopened by a person's reply: those
        confirms answer 409 and are not made, the other is, and one warning banner on the review section names each
        with why and offers [변경 보기]."""
        edit_stored(lambda rows: [r.update(done_at="2020-01-01 00:00:00") for r in rows if r["id"] == self.p1])
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2, self.p4)
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.reopen_pin(self.p1, post_authority(store, dict(LOCAL_ACTOR), "reopen", self.p1))
        self.close(self.p1, reply="alpha fixed again")
        ps.APP.pin_lifecycle.reply_pin(self.p2, "아직 아닙니다", post_authority(store, A, "reply", self.p2))
        page.click("#rv-go")
        self.send_now(page)
        banner = page.wait_for_selector(".nt-banner.nk-warn[role=alert]:has-text('3건 중 1건 확인')", timeout=10000)
        text = banner.inner_text()
        self.assertIn("#%d 다시 닫힘(새 결과를 보고 확인)" % self.p1, text)
        self.assertIn("#%d 그사이 다시 열림" % self.p2, text)
        self.assertIn("변경 보기", text)
        self.assertEqual([self.state(p) for p in (self.p1, self.p2, self.p4)], ["review", "open", "done"])

    def test_each_row_needs_a_close_time_or_event_for_confirmation(self):
        """Use whichever identifier is present on an old pin. Keep an unidentifiable result in review."""
        edit_stored(lambda rows: [r.update(done_at="") for r in rows if r["id"] in (self.p1, self.p2)])
        edit_stored(lambda rows: [r.update(thread=[]) for r in rows if r["id"] in (self.p1, self.p4)])
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2, self.p4)
        page.click("#rv-go")
        self.send_now(page)
        settle(page)
        sent = {c["id"]: c["body"] for c in page.evaluate("CONFIRMS")}
        self.assertEqual(sent, {self.p2: {"close_id": 1}, self.p4: {"done_at": self.done_at(self.p4)}})
        self.assertEqual(self.state(self.p1), "review")
        self.assertIn("닫기 기록", page.inner_text("#sec-review .nt-banner"))

    def test_a_row_closed_again_in_the_same_second_does_not_take_the_old_tick(self):
        """The new result has an identical timestamp and reference. Only the unchanged row can be confirmed."""
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        at = self.done_at(self.p1)
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.reopen_pin(self.p1, post_authority(store, dict(LOCAL_ACTOR), "reopen", self.p1))
        self.close(self.p1, reply="alpha fixed again", ref="PR #9")
        edit_stored(lambda rows: [r.update(done_at=at) for r in rows if r["id"] == self.p1])
        page.evaluate("loadPins()")
        page.click("#rv-go")
        self.send_now(page)
        settle(page)
        self.assertEqual([self.state(self.p1), self.state(self.p2)], ["review", "done"])
        self.assertIn("#%d 다시 닫힘" % self.p1, page.inner_text("#sec-review .nt-banner"))

    def test_a_confirm_that_did_not_reach_the_server_is_sent_again_by_retry_with_the_same_close(self):
        """A confirm with no answer leaves its pin awaiting review and back in the picking list; an error banner names it
        and its [다시 시도] sends that pin alone again, with the done_at its row showed."""
        self.unreached.add(self.p2)
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        page.click("#rv-go")
        self.send_now(page)
        banner = page.wait_for_selector(".nt-banner.nk-err[role=alert]:has-text('2건 중 1건 확인')", timeout=10000)
        self.assertIn("#%d 서버에 닿지 않아 보내지 못함" % self.p2, banner.inner_text())
        page.wait_for_selector('#review-pins .rv-row[data-id="%d"]' % self.p2)
        self.assertEqual((self.state(self.p1), self.state(self.p2)), ("done", "review"))
        self.unreached.clear()
        page.click(".nt-banner.nk-err [data-act=notice-act]")
        page.wait_for_function("CONFIRMS.length===3&&CONFIRMING.size===0")
        settle(page)
        first, again = [c for c in page.evaluate("CONFIRMS") if c["id"] == self.p2]
        self.assertEqual(again["body"], first["body"])
        self.assertEqual(again["body"], self.close_fields(self.p2))
        self.assertEqual(self.state(self.p2), "done")

    def test_a_confirm_left_unanswered_holds_back_neither_the_others_nor_the_banner(self):
        """One confirm the network never answers, one that fails at once and one that goes through: the failed pin is back
        in the list by the next list read, while the held one is still out; after CONFIRM_SEND_MS (15s, on the page's clock) the
        held one is given up, and one error banner names both as not sent and offers [다시 시도]."""
        self.unreached.add(self.p1)
        self.held.add(self.p2)
        page = self.review_page(clock=datetime.now(ZoneInfo("UTC")))
        self.pick(page)
        self.tick(page, self.p1, self.p2, self.p4)
        page.click("#rv-go")
        self.send_now(page)
        page.wait_for_function("CONFIRMS.length===3")
        page.clock.run_for(6000)  # a list read after the answers that came
        page.wait_for_selector('#review-pins .rv-row[data-id="%d"]' % self.p1)
        self.assertEqual(page.evaluate("[...CONFIRMING]"), [self.p2])
        self.assertEqual((self.state(self.p1), self.state(self.p4)), ("review", "done"))
        page.clock.run_for(16000)
        banner = page.wait_for_selector(".nt-banner.nk-err[role=alert]:has-text('3건 중 1건 확인')", timeout=10000)
        self.assertIn("#%d, #%d 서버에 닿지 않아 보내지 못함" % (self.p1, self.p2), banner.inner_text())
        self.assertIn("다시 시도", banner.inner_text())
        self.assertEqual(page.evaluate("CONFIRMING.size"), 0)

    def test_the_banner_and_its_retry_do_not_wait_for_the_list_read(self):
        """The outcome is said once the confirms are answered, even while the list read that follows is held by the
        network; its [다시 시도] sends the unreached pin again then too (the lists have not shown it back yet)."""
        self.unreached.add(self.p2)
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        page.click("#rv-go")
        self.hold_reads = True
        self.send_now(page)
        page.wait_for_selector(".nt-banner.nk-err[role=alert]:has-text('2건 중 1건 확인')", timeout=10000)
        self.unreached.clear()
        page.click(".nt-banner.nk-err [data-act=notice-act]")
        page.wait_for_function("CONFIRMS.length===3&&CONFIRMING.size===0")
        self.assertEqual((self.state(self.p1), self.state(self.p2)), ("done", "done"))
        self.assertTrue(self.holding, "a list read was held meanwhile")

    def test_the_retry_keeps_its_banner_busy_until_it_is_answered(self):
        """[다시 시도] sends again and its banner stays, its button busy, until the answer comes (§알림 자리: an action that
        sends a request keeps its message until it is answered); then the pin is done and the banner goes."""
        self.unreached.add(self.p2)
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        page.click("#rv-go")
        self.send_now(page)
        page.wait_for_selector(".nt-banner.nk-err[role=alert]:has-text('2건 중 1건 확인')", timeout=10000)
        self.unreached.clear()
        self.held.add(self.p2)
        page.click(".nt-banner.nk-err [data-act=notice-act]")
        page.wait_for_function("CONFIRMS.length===3")
        self.assertTrue(page.is_visible(".nt-banner.nk-err [data-act=notice-act][aria-busy=true]"))
        self.assertEqual(page.evaluate("[...CONFIRMING]"), [self.p2])
        route = self.holding.pop()
        route.fulfill(**self.answer(route.request))
        page.wait_for_function("CONFIRMING.size===0&&!document.querySelector('.nt-banner.nk-err')")
        self.assertEqual(self.state(self.p2), "done")

    def test_a_banner_moved_when_the_review_section_hides_keeps_its_focus(self):
        """The outcome banner stands under the review section's head before the list is read again; when that read
        empties the section, the banner moves to the list's top - and a focus on its [x] stays on it."""
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.confirm_pin(self.bare, post_authority(store, A, "confirm", self.bare))
        page = self.review_page()
        self.pick(page)
        page.click("label.rv-all")
        settle(page)
        ps.APP.pin_lifecycle.reply_pin(self.p2, "아직 아닙니다", post_authority(store, A, "reply", self.p2))
        page.click("#rv-go")
        self.hold_reads = True
        self.send_now(page)
        page.wait_for_selector(".nt-banner.nk-warn:has-text('4건 중 3건 확인')", timeout=10000)
        self.assertEqual(page.evaluate("document.querySelector('.nt-banner.nk-warn').parentElement.id"), "sec-review")
        page.keyboard.press("Shift")
        page.focus(".nt-banner.nk-warn [data-act=notice-x]")
        self.hold_reads = False
        while self.holding:
            route = self.holding.pop(0)
            route.fulfill(**self.answer(route.request))
        page.wait_for_function("document.querySelector('#sec-review').hidden")
        settle(page)
        self.assertEqual(
            page.evaluate(
                "[document.activeElement.matches('.nt-banner [data-act=notice-x]'), document.activeElement.closest('.nt-banner').parentElement.id]"
            ),
            [True, "list"],
        )

    def test_hiding_the_page_starts_every_confirm_at_once(self):
        """When the page is hidden while the undo row stands (a tab switched, a window closed), every confirm starts in
        that same moment - not one after another's answer, which a closing page would never wait for."""
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1, self.p2, self.p4)
        page.click("#rv-go")
        started = page.evaluate(
            "()=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});"
            "document.dispatchEvent(new Event('visibilitychange')); return CONFIRMS.map(c=>c.id);}"
        )
        self.assertCountEqual(started, [self.p1, self.p2, self.p4])
        page.wait_for_function("CONFIRMING.size===0")
        self.assertEqual([self.state(p) for p in (self.p1, self.p2, self.p4)], ["done"] * 3)

    def test_ticked_confirms_sent_early_do_not_pass_a_reply_before_them(self):
        """A reply that opens a pin again still waits when that pin is ticked with another, and [x] sends the confirms at
        once: the reply goes first, its pin stays open and the banner says so, and the other pin is done. The other way
        round the pin would be confirmed, and seconds later open again without a word."""
        page = self.review_page()
        page.evaluate("id=>{OPEN_CARDS.add(id);drawPins();}", self.p1)
        card = '#review-pins .pin[data-id="%d"]' % self.p1
        page.click(card + ' .acts [data-act="reply-open"]')
        page.fill(card + " textarea.r-text", "아직 아닙니다")
        page.click(card + ' [data-act="reply-send"]')
        self.pick(page)
        self.tick(page, self.p1, self.p2)
        page.click("#rv-go")
        page.locator("#review-pins .nt-row, #sec-review .nt-row").filter(has_text="2건 확인").locator(
            "[data-act=notice-x]"
        ).click()
        banner = page.wait_for_selector(".nt-banner:has-text('2건 중 1건 확인')", timeout=10000)
        self.assertIn("#%d 그사이 다시 열림" % self.p1, banner.inner_text())
        self.assertEqual([self.state(self.p1), self.state(self.p2)], ["open", "done"])
        record = find_record(ps.APP.snapshot_pins(), self.p1)
        self.assertEqual([entry["ev"] for entry in record["thread"]], ["close", "reopen"])

    def test_the_keyboard_alone_picks_ticks_confirms_undoes_and_ends(self):
        """Enter on [골라서 확인] picks and puts the focus on [모두 고르기]; Space ticks all; Tab goes to [N건 확인], then
        through the rows in order - the first row (no result) offers [카드에서 확인] and [변경 보기], the next its box
        (Space clears it) and its [변경 보기]; Enter on [N건 확인] confirms and puts the focus on the undo; Enter undoes;
        Esc ends the pick, the focus back on [골라서 확인]."""
        page = self.review_page()
        page.keyboard.press("Shift")
        page.focus("#review-pick")
        page.keyboard.press("Enter")
        page.wait_for_selector("#rv-bar:not([hidden])")
        self.assertEqual(page.evaluate("document.activeElement.id"), "rv-all")
        page.keyboard.press("Space")
        settle(page)
        self.assertEqual(len(self.ticked(page)), 4)
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "rv-go")
        here = "[+document.activeElement.closest('.rv-row').dataset.id, document.activeElement.dataset.act||'box']"
        rows = page.evaluate("[...document.querySelectorAll('#review-pins .rv-row')].map(r=>+r.dataset.id)")
        self.assertEqual(rows[0], self.bare)
        first = rows[1]
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(here), [self.bare, "rv-card"])
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(here), [self.bare, "change"])
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(here), [first, "box"])
        page.keyboard.press("Space")
        settle(page)
        self.assertNotIn(first, self.ticked(page))
        self.assertEqual(page.evaluate(here), [first, "box"])
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(here), [first, "change"])
        for _ in range(4):
            page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "rv-go")
        page.keyboard.press("Enter")
        page.wait_for_selector(".nt:has-text('핀 3건 확인')")
        self.assertTrue(page.evaluate("document.activeElement.matches('.nt .nt-act')"))
        page.keyboard.press("Enter")
        page.wait_for_selector("#rv-bar:not([hidden])")
        settle(page)
        self.assertEqual(len(self.ticked(page)), 3)
        self.assertEqual(page.evaluate("document.activeElement.id"), "rv-go")
        if not page.evaluate("TIP.hidden"):  # a description shown for the focus is the top thing: its own Esc
            page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate("[document.activeElement.id, REVIEW_PICK]"), ["review-pick", None])
        self.assertEqual(page.get_attribute("#review-pick", "aria-pressed"), "false")
        self.assertEqual(page.evaluate("CONFIRMS.length"), 0)

    def test_a_jump_to_the_section_leaves_its_first_card_or_row_under_its_head_on_a_phone(self):
        """[검토 M] (gotoReview) and [골라서 확인] bring the review section to the top of the phone's sheet with the row of
        tools under the stuck tool bar, the pick line under that while picking, and the first card - or the first row -
        wholly under them, not behind them."""
        page = self.review_page(**DEVICES["phone"])
        under = """sel => {const R = s => document.querySelector(s).getBoundingClientRect(), bar = R('#bar1'), tools = R('#list-tools');
          const head = document.querySelector('#sec-review>.sec-head'), h = head.offsetHeight ? head.getBoundingClientRect() : tools;
          return [tools.top >= bar.bottom - 0.5 && (h === tools || h.top >= tools.bottom - 0.5), R(sel).top >= h.bottom - 0.5];}"""
        page.evaluate("document.querySelector('#right').scrollTop = 0; gotoReview()")
        settle(page)
        self.assertEqual(page.evaluate(under, "#review-pins .pin.card"), [True, True])
        page.evaluate("document.querySelector('#right').scrollTop = 0")
        self.pick(page)
        self.assertEqual(page.evaluate(under, "#review-pins .rv-row"), [True, True])

    def test_a_redraw_keeps_the_row_being_read_where_it_stands(self):
        """A list read that makes a row above the view taller (its pin's explanation now five lines) leaves the rows in
        view where they stood on screen, as the cards do (listKeep: the first row in view keeps its place)."""
        for lo in range(5, 37, 4):
            pid = add_pin({"file": str(self.main), "lo": lo, "hi": lo, "page": 1, "note": "more %d" % lo}, A).record[
                "id"
            ]
            self.close(pid, reply="fixed %d" % lo)
        page = self.review_page()
        self.pick(page)
        ids = page.evaluate("[...document.querySelectorAll('#review-pins .rv-row')].map(r=>+r.dataset.id)")
        read = ids[8]
        y = "id=>document.querySelector('#review-pins .rv-row[data-id=\"'+id+'\"]').getBoundingClientRect().top"
        page.evaluate(
            "id=>{const r=document.querySelector('#review-pins .rv-row[data-id=\"'+id+'\"]'); r.scrollIntoView({block:'center'});}",
            read,
        )
        settle(page)
        above = page.evaluate(
            """() => {const top = document.querySelector('#list').getBoundingClientRect().top;
              return +[...document.querySelectorAll('#review-pins .rv-row')].filter(r => r.getBoundingClientRect().bottom < top)
                .pop().dataset.id;}"""
        )
        before = page.evaluate(y, read)
        edit_stored(
            lambda rows: [
                r.update(close_reply="\n".join("line %d" % i for i in range(5))) for r in rows if r["id"] == above
            ]
        )
        page.evaluate("loadPins()")
        page.wait_for_function(
            "id=>(document.querySelector('#review-pins .rv-row[data-id=\"'+id+'\"] .rv-ans')||{}).innerText.includes('line 4')",
            arg=above,
        )
        settle(page)
        self.assertAlmostEqual(page.evaluate(y, read), before, delta=1)

    def test_a_pin_reference_reaches_its_row_while_picking(self):
        """While the section picks, a #N (gotoPinRef) to an awaiting-review pin out of view brings its row into view and,
        by keyboard, focuses its box - the cards it looked for are not there."""
        for lo in range(5, 37, 4):
            pid = add_pin({"file": str(self.main), "lo": lo, "hi": lo, "page": 1, "note": "more %d" % lo}, A).record[
                "id"
            ]
            self.close(pid, reply="fixed %d" % lo)
        page = self.review_page()
        self.pick(page)
        far = page.evaluate("+[...document.querySelectorAll('#review-pins .rv-row')].pop().dataset.id")
        page.evaluate("document.querySelector('#list').scrollTop = 0")
        page.evaluate("id=>gotoPinRef(id,true)", far)
        settle(page)
        got = page.evaluate(
            """id => {const r = document.querySelector('#review-pins .rv-row[data-id="' + id + '"]').getBoundingClientRect(),
              s = document.querySelector('#list').getBoundingClientRect(), a = document.activeElement;
              return [r.top >= s.top && r.bottom <= s.bottom, a.matches('.rv-row[data-id="' + id + '"] input[data-pick]'), !!REVIEW_PICK];}""",
            far,
        )
        self.assertEqual(got, [True, True, True])

    def test_esc_closes_a_showing_description_first_then_the_pick(self):
        """Esc closes the top thing only: with [골라서 확인]'s description showing after a keyboard focus, the first Esc closes
        the description and the pick stays; the next ends the pick."""
        page = self.review_page()
        self.pick(page)
        for _ in range(4):  # from [모두 고르기] back over the tools after it to [골라서 확인], by keyboard
            page.keyboard.press("Shift+Tab")
            if page.evaluate("document.activeElement.id") == "review-pick":
                break
        self.assertEqual(page.evaluate("document.activeElement.id"), "review-pick")
        page.wait_for_selector("#tip:not([hidden])", timeout=5000)
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate("[TIP.hidden, REVIEW_PICK!==null]"), [True, True])
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate("REVIEW_PICK"), None)

    def test_a_redraw_keeps_the_focus_on_the_same_of_two_pin_references(self):
        """An explanation naming two pins has two #N links of one kind; the redraw gives the focus back to the one that had
        it, not to the first - an Enter then would open the other pin."""
        edit_stored(
            lambda rows: [
                r.update(close_reply="#%d 와 #%d 를 함께 고쳤습니다" % (self.p1, self.p2))
                for r in rows
                if r["id"] == self.p4
            ]
        )
        page = self.review_page()
        self.pick(page)
        refs = '#review-pins .rv-row[data-id="%d"] [data-act=pin-ref]' % self.p4
        page.keyboard.press("Shift")
        page.evaluate("s=>document.querySelectorAll(s)[1].focus()", refs)
        self.assertEqual(page.evaluate("+document.activeElement.dataset.ref"), self.p2)
        page.evaluate("drawPins()")
        self.assertEqual(page.evaluate("+document.activeElement.dataset.ref"), self.p2)

    def test_a_redraw_keeps_the_focus_and_the_ticks(self):
        """The list's redraw (the five-second sync) draws the rows anew: the focused box keeps the focus and every tick
        stays."""
        page = self.review_page()
        self.pick(page)
        self.tick(page, self.p1)
        page.keyboard.press("Shift")
        page.focus('#review-pins input[data-pick="%d"]' % self.p2)
        page.keyboard.press("Space")
        settle(page)
        page.evaluate("loadPins().then(()=>drawPins())")
        settle(page)
        self.assertEqual(page.evaluate("+document.activeElement.dataset.pick"), self.p2)
        self.assertCountEqual(self.ticked(page), [self.p1, self.p2])


# The readings ReviewPickLayout holds to the design system, from MEASURE's label and hit (window.__m).
GEOMETRY = """() => {
  const R = e => {const b = e.getBoundingClientRect(); return {x: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height,
    cx: b.left + b.width / 2, cy: b.top + b.height / 2};};
  const q = s => document.querySelector(s), hitH = e => {const h = __m.hit(e); return h.t + h.b;};
  const box = q('#rv-all'), go = q('#rv-go'), lbl = q('label.rv-all');
  const out = {chev: R(q('#review-toggle .ic')), pick: R(q('#review-pick')), head: R(q('#sec-review>.sec-head')),
    all: R(box), go: R(go), goInk: __m.label(go, box), allInk: __m.label(lbl.querySelector('.lbl'), box),
    allHit: hitH(lbl), goHit: hitH(go), pickHit: hitH(q('#review-pick')),
    bar: {sw: q('#rv-bar').scrollWidth, cw: q('#rv-bar').clientWidth}, pins: R(q('#review-pins')),
    list: {sw: q('#list').scrollWidth, cw: q('#list').clientWidth}, rows: []};
  for (const row of document.querySelectorAll('#review-pins .rv-row')) {
    const b = row.querySelector('input[data-pick]'), h = row.querySelector('.rv-h'), chg = row.querySelector('.rv-chg');
    row.scrollIntoView({block: 'end'});   // its press areas are read where the stuck head does not cover it (a short sheet has no room to centre it)
    out.rows.push({id: +row.dataset.id, row: R(row), box: R(b), h: R(h), chg: R(chg), keys: [...row.querySelectorAll('.rv-k')].map(R),
      ask: R(row.querySelector('.rv-ask')), ans: R(row.querySelector('.rv-ans')), label: R(row.querySelector('label.rv-ck')),
      ink: __m.label(h, b), chgInk: __m.label(chg, b), labelHit: hitH(row.querySelector('label.rv-ck')), chgHit: hitH(chg),
      card: row.querySelector('[data-act=rv-card]') ? Object.assign(R(row.querySelector('[data-act=rv-card]')),
        {hit: hitH(row.querySelector('[data-act=rv-card]'))}) : null,
      sw: row.scrollWidth, cw: row.clientWidth});}
  return out;}"""
# The drawn look of the boxes and the colours they stand in, in the theme on screen. Colours are read through a canvas, so
# any colour the browser computes (color-mix, oklab) comes back as 8-bit sRGB; a row's surface is its tint over the panel.
LOOKS = """() => {
  const c = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const rgba = s => {c.clearRect(0, 0, 1, 1); c.fillStyle = '#000'; c.fillStyle = s; c.fillRect(0, 0, 1, 1);
    const d = c.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255];};
  const over = (f, b) => [0, 1, 2].map(i => f[i] * f[3] + b[i] * (1 - f[3])).concat([1]);
  const lum = p => {const l = p.slice(0, 3).map(v => {v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;});
    return 0.2126 * l[0] + 0.7152 * l[1] + 0.0722 * l[2];};
  const ratio = (a, b) => {const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);};
  const panel = rgba(getComputedStyle(document.querySelector('#right')).backgroundColor);
  const surface = row => over(rgba(getComputedStyle(row).backgroundColor), panel);
  const look = (input, row) => {const s = getComputedStyle(input), bg = surface(row), edge = over(rgba(s.borderTopColor), bg);
    const fill = over(rgba(s.backgroundColor), bg), ic = input.parentElement.querySelector('.ic:not([style*=hidden])');
    return {w: parseFloat(s.width), h: parseFloat(s.height), radius: s.borderTopLeftRadius, border: s.borderTopWidth,
      edge: ratio(edge, bg), fill: ratio(fill, bg),
      tick: input.checked || input.indeterminate ? ratio(rgba(getComputedStyle(input.parentElement.querySelector(
        input.indeterminate ? '.ic-minus' : '.ic-check')).color), fill) : null};};
  const on = document.querySelector('#review-pins .rv-row.on'), off = document.querySelector('#review-pins .rv-row:not(.on):not(.off)');
  return {ticked: look(on.querySelector('input'), on), clear: look(off.querySelector('input'), off),
    half: look(document.querySelector('#rv-all'), document.querySelector('#sec-review>.sec-head'))};}"""
# Elements in the review section with a visible border on all four sides inside another such element (§한 겹 담기).
NESTED = """() => {const four = e => {const s = getComputedStyle(e);
    return ['Top', 'Right', 'Bottom', 'Left'].every(k => parseFloat(s['border' + k + 'Width']) > 0 && s['border' + k + 'Style'] !== 'none'
      && !/rgba\\(.*, 0\\)$|transparent/.test(s['border' + k + 'Color']));};
  const root = document.querySelector('#sec-review'), bad = [];
  for (const e of root.querySelectorAll('*')) {if (e.matches('input') || !four(e)) continue;
    for (let a = e.parentElement; a && a !== root; a = a.parentElement) if (four(a)) {bad.push(e.className + ' in ' + a.className); break;}}
  return bad;}"""


class ReviewPickLayout(ReviewPickBase):
    """The pick line and the result rows against the design system (docs/handbook/viewer.md §컴포넌트 규격, §글자 가운데,
    §한 겹 담기) on a desktop, a tablet, an unfolded foldable and a phone, in the bundled font: one box column centred
    under the head's chevron, the rows' text on one line under #N, '요청' and '답' on one column, one right edge for
    [N건 확인] and the rows' [변경 보기], every control centred on its line's cap height, whole-pixel heights, press
    areas of 24px (mouse) or 44px (touch), nothing wider than the panel, no box in a box, and boxes whose edge and tick
    read at 3:1 in both themes."""

    def picked(self, device):
        """The viewer on device picking, one row ticked and MEASURE installed. The row of tools stands where it stood
        before the pick: the pick line under it does not move the button that started it."""
        page = self.review_page(**device)
        self.assertEqual(fonts_ready(page), "loaded")
        line = (
            "['#list-order','#review-pick'].map(s=>document.querySelector(s).getBoundingClientRect().top-"
            "document.querySelector('#list-tools').getBoundingClientRect().top)"
        )
        before = page.evaluate(line)
        self.pick(page)
        self.assertEqual(page.evaluate(line), before, "the row of tools moved")
        self.tick(page, self.p4)
        page.evaluate(MEASURE)
        page.mouse.move(1, 1)
        settle(page)
        return page

    def test_the_rows_and_the_pick_line_line_up_on_every_device(self):
        """The alignment rules of the spec, measured on the four device classes - with a reference near the longest a close
        takes (a commit URL), which must wrap inside the row rather than run past it."""
        edit_stored(
            lambda rows: [
                r.update(close_ref="https://github.com/example/a-long-repository-name/commit/0123456789abcdef0123")
                for r in rows
                if r["id"] == self.p4
            ]
        )
        for name, device in DEVICES.items():
            with self.subTest(device=name):
                page = self.picked(device)
                touch = bool(device.get("has_touch"))
                need = 44 if touch else 24
                g = page.evaluate(GEOMETRY)
                self.assertEqual(len(g["rows"]), 5)
                chev_cx = g["chev"]["cx"]
                if not page.is_visible("#sheet-tabs"):
                    self.assertAlmostEqual(g["all"]["cx"], chev_cx, delta=TOL, msg="the bar's box under the chevron")
                for row in g["rows"]:
                    where = "%s row #%d" % (name, row["id"])
                    self.assertAlmostEqual(row["box"]["x"], g["all"]["x"], delta=TOL, msg=where + ": one box column")
                    self.assertAlmostEqual(row["keys"][0]["x"], row["h"]["x"], delta=TOL, msg=where + ": text under #N")
                    self.assertAlmostEqual(row["keys"][1]["x"], row["h"]["x"], delta=TOL, msg=where)
                    self.assertAlmostEqual(row["ask"]["x"], row["ans"]["x"], delta=TOL, msg=where + ": 요청 and 답")
                    self.assertAlmostEqual(row["chg"]["r"], g["go"]["r"], delta=TOL, msg=where + ": right edge")
                    self.assertAlmostEqual(abs(row["ink"]["cap"]), 0, delta=TOL, msg=where + ": #N's caps on the box")
                    self.assertAlmostEqual(abs(row["ink"]["digits"]), 0, delta=TOL, msg=where + ": #N's digits")
                    self.assertAlmostEqual(
                        abs(row["chgInk"]["cap"]), 0, delta=TOL, msg=where + ": [변경 보기] on the box"
                    )
                    self.assertAlmostEqual(abs(row["chgInk"]["hangul"]), 0, delta=TOL, msg=where + ": its Hangul")
                    self.assertEqual(row["box"]["w"], 16, where)
                    self.assertEqual(row["box"]["h"], 16, where)
                    self.assertEqual(row["label"]["h"], round(row["label"]["h"]), where + ": whole px")
                    self.assertEqual(row["chg"]["h"], round(row["chg"]["h"]), where + ": whole px")
                    self.assertEqual(row["row"]["h"], round(row["row"]["h"]), where + ": the next row on a whole px")
                    self.assertGreaterEqual(row["labelHit"], need - TOL, where + ": the box's press area")
                    self.assertGreaterEqual(row["chgHit"], need - TOL, where + ": [변경 보기]'s press area")
                    self.assertEqual((row["label"]["h"], row["chg"]["h"]), (24, 24), where + ": the first line is 24px")
                    self.assertAlmostEqual(
                        row["row"]["x"], g["pins"]["x"], delta=TOL, msg=where + ": across the content"
                    )
                    self.assertAlmostEqual(
                        row["row"]["r"], g["pins"]["r"], delta=TOL, msg=where + ": across the content"
                    )
                    self.assertLessEqual(row["sw"], row["cw"], where + ": nothing wider than the row")
                    if row["card"]:  # [카드에서 확인] stands on the first line with [변경 보기]
                        self.assertEqual(row["card"]["h"], 24, where + ": [카드에서 확인] on the first line")
                        self.assertAlmostEqual(row["card"]["cy"], row["box"]["cy"], delta=TOL, msg=where)
                        self.assertGreaterEqual(
                            row["card"]["hit"], need - TOL, where + ": [카드에서 확인]'s press area"
                        )
                self.assertAlmostEqual(g["go"]["r"], g["pins"]["r"], delta=TOL, msg=name + ": the cards' right edge")
                self.assertAlmostEqual(abs(g["allInk"]["cap"]), 0, delta=TOL, msg=name + ": [모두 고르기] on its box")
                self.assertAlmostEqual(abs(g["allInk"]["hangul"]), 0, delta=TOL, msg=name + ": its Hangul")
                self.assertAlmostEqual(
                    abs(g["goInk"]["cap"]), 0, delta=TOL, msg=name + ": [N건 확인] on the box's line"
                )
                for key in ("allHit", "goHit", "pickHit"):
                    self.assertGreaterEqual(g[key], need - TOL, "%s: %s" % (name, key))
                self.assertLessEqual(g["bar"]["sw"], g["bar"]["cw"], name + ": the pick line on one line")
                self.assertLessEqual(g["go"]["b"], g["head"]["b"] + TOL, name + ": [N건 확인] in the head")
                self.assertLessEqual(g["list"]["sw"], g["list"]["cw"], name + ": nothing wider than the list")
                self.assertEqual(page.evaluate(NESTED), [], name)
                page.context.close()

    def test_the_boxes_read_at_3_to_1_and_are_drawn_to_the_token_in_both_themes(self):
        """A clear box's edge, a ticked box's fill and the tick or the half-tick mark read at 3:1 against what they stand
        on (WCAG 1.4.11) in the light and the dark theme; every box is --check (16px) with --radius-sm and a 1px edge."""
        page = self.picked(DEVICES["desktop"])
        self.tick(page, self.p1)  # two of four ticked: [모두 고르기] is half ticked
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                page.evaluate("()=>document.getAnimations().forEach(a=>a.finish())")
                settle(page)
                looks = page.evaluate(LOOKS)
                for key, look in looks.items():
                    where = "%s %s" % (theme, key)
                    self.assertEqual(
                        (look["w"], look["h"], look["radius"], look["border"]), (16, 16, "4px", "1px"), where
                    )
                self.assertGreaterEqual(looks["clear"]["edge"], 3, theme + ": a clear box's edge")
                for key in ("ticked", "half"):
                    self.assertGreaterEqual(looks[key]["fill"], 3, "%s: a %s box's fill" % (theme, key))
                    self.assertGreaterEqual(looks[key]["tick"], 3, "%s: the %s box's mark" % (theme, key))


class ReviewPickOutcome(unittest.TestCase):
    """confirmOutcome and confirmsBanner under node with the real i18n: what each answer of one confirm means, and the banner for a
    send whose confirms did not all go through."""

    def setUp(self):
        """Skip without node, unless LIMN_TEST_REQUIRE_NODE=1 makes that a failure."""
        if not shutil.which("node"):
            if os.environ.get("LIMN_TEST_REQUIRE_NODE") == "1":
                self.fail("node required (LIMN_TEST_REQUIRE_NODE=1) but not installed")
            self.skipTest("node not available")

    def run_js(self, lang, expr):
        """The JSON value of expr, run after the real confirmOutcome, confirmsBanner, pinState and the i18n of lang."""
        js = "\n".join(
            [
                js_i18n(lang),
                extract_js_fn("pinState"),
                helpers_js.module_declaration(open_review_pick(), "CONFIRM_OUTCOME"),
                extract_js_fn("isRefusal"),
                extract_js_fn("confirmOutcome"),
                extract_js_fn("confirmsBanner"),
                "console.log(JSON.stringify(%s));" % expr,
            ]
        )
        return json.loads(run_node(js))

    def test_each_answer_of_a_confirm_has_one_outcome(self):
        """200 ok is done; 409 open is reopened; 409 conflict is closed again while the pin still awaits review, done by a
        person otherwise (and closed again when the body has no pin); 200 ok:false is gone; an answer whose body could not
        be read is unreached, not gone; a refusal with a status keeps its text; an error without a status is the one
        [다시 시도] sends again."""
        got = self.run_js(
            "ko",
            """[confirmOutcome({status:200,data:{ok:true}}), confirmOutcome({status:409,data:{error:'open'}}),
              confirmOutcome({status:409,data:{error:'conflict',pin:{state:'review'}}}),
              confirmOutcome({status:409,data:{error:'conflict',pin:{state:'done'}}}),
              confirmOutcome({status:409,data:{error:'conflict'}}), confirmOutcome({status:200,data:{ok:false,pin:null}}),
              confirmOutcome({status:200,data:null}),
              confirmOutcome(null,{status:403,data:{error:'확인은 사람이 합니다'}}), confirmOutcome(null,{})]""",
        )
        self.assertEqual(
            got,
            [
                {"out": "ok"},
                {"out": "reopened"},
                {"out": "closed-again"},
                {"out": "done"},
                {"out": "closed-again"},
                {"out": "gone"},
                {"out": "unreached"},
                {"out": "refused", "why": "확인은 사람이 합니다"},
                {"out": "unreached"},
            ],
        )

    def test_the_banner_names_each_pin_with_why_and_takes_the_kind_of_the_worst(self):
        """All done is no banner. Otherwise 'N건 중 K건 확인 — ' and the pins by kind; an unreached pin makes it an error,
        a closed-again, reopened, gone or refused pin a warning, and pins only done by a person meanwhile an info."""
        got = self.run_js(
            "ko",
            """[confirmsBanner([{id:1,out:'ok'},{id:2,out:'ok'}]),
              confirmsBanner([{id:1,out:'ok'},{id:2,out:'closed-again'},{id:3,out:'reopened'},{id:4,out:'unreached'}]),
              confirmsBanner([{id:1,out:'ok'},{id:5,out:'refused',why:'거절'}]), confirmsBanner([{id:1,out:'ok'},{id:6,out:'done'}])]""",
        )
        self.assertIsNone(got[0])
        self.assertEqual(
            got[1],
            {
                "msg": "4건 중 1건 확인 — #2 다시 닫힘(새 결과를 보고 확인) · #3 그사이 다시 열림 · #4 서버에 닿지 않아 보내지 못함",
                "kind": "err",
            },
        )
        self.assertEqual(got[2], {"msg": "2건 중 1건 확인 — #5 거절됨: 거절", "kind": "warn"})
        self.assertEqual(got[3], {"msg": "2건 중 1건 확인 — #6 이미 완료로 닫힘", "kind": "info"})

    def test_a_body_the_signal_cuts_off_is_no_answer(self):
        """api() with a signal that aborts while the answer's body is read rejects (the confirm is then unreached, not an
        empty answer); a body that is not JSON, with no signal aborted, is still an answer with no data."""
        js = "\n".join(
            [
                js_i18n("ko"),
                "function sourceOk(){} function apiFailed(){}",
                JS_OFFLINE_STUBS,
                js_seam_wired("setRequestFallback", late=True),
                extract_js_fn("endpointUrl"),
                extract_js_fn("isExpected"),
                "let pendingWrites=0;",
                js_request_api(),
                extract_js_fn("api"),
                """globalThis.fetch=(u,init)=>Promise.resolve({status:200,json:()=>new Promise((ok,no)=>{
                  if(!init.signal){no(new SyntaxError('not JSON'));return;}
                  init.signal.addEventListener('abort',()=>{const e=new Error('aborted');e.name='AbortError';no(e);});})});
                const stop=new AbortController();
                const cut=api('POST /x',{silent:true,signal:stop.signal}).then(r=>'answered',e=>'threw '+e.name);
                setTimeout(()=>stop.abort(),0);   // once the body is being read
                const plain=api('POST /y',{silent:true}).then(r=>'answered '+JSON.stringify(r.data),e=>'threw '+e.name);
                Promise.all([cut,plain]).then(v=>console.log(JSON.stringify(v)));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), ["threw AbortError", "answered null"])

    def test_the_banner_reads_in_english(self):
        """The same banner in English through the table, with one dash: the banner shows what is before it as its title."""
        got = self.run_js("en", "confirmsBanner([{id:1,out:'ok'},{id:2,out:'closed-again'},{id:4,out:'unreached'}])")
        self.assertEqual(
            got["msg"],
            "Confirmed 1 of 3 — #2 closed again (look at the new result, then confirm) · #4 not sent (the server could not be reached)",
        )


def open_review_pick():
    """The code of pins/flow-review-pick.ts, its types taken out (helpers_js.module_text)."""
    from pathlib import Path

    return helpers_js.module_text(Path(__file__).resolve().parents[1] / "js" / "pins" / "flow-review-pick.ts")


if __name__ == "__main__":
    unittest.main()
