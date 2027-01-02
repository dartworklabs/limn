"""Save, edit, and append preserve later input and concurrent notes in the real viewer."""

from helpers import add_pin, find_record, ps, trash_records
from helpers_access import ALICE, BOB, CAROL, actor
from helpers_browser import BrowserBase, clock_now, clock_still, ime_commit, ime_compose, settle, until


class ComposerRetry(BrowserBase):
    """A retry identifies the original write even after lost replies, refused requests and deletion in another tab."""

    def lose_answer(self, route):
        """Let the real handler process a write or its keyed lookup without delivering the response."""
        self.answer(route.request)
        route.abort()

    def open_note(self, clock=None):
        """Prepare a draft with polling controlled by the test so only the intended read can lose its answer."""
        page = self.open(0, clock=clock)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.open_composer(page)
        page.fill("#note", "Check wording")
        return page

    def uncertain_save(self, *, lose_list=False, clock=None):
        """Commit a note but lose its response and either the keyed reply or the following Trash read."""
        page = self.open_note(clock)
        if lose_list:
            page.route("**/api/pins/dropped", lambda route: route.abort(), times=1)
        page.route("**/api/pin", self.lose_answer, times=1 if lose_list else 2)
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual(page.input_value("#note"), "Check wording")
        self.assertTrue(page.inner_text("#btn-save").startswith("다시 저장"))
        (saved,) = ps.APP.snapshot_pins()
        return page, saved.core.id

    def hold_answer(self, held):
        """A route on which the server handles the write and its answer waits in held."""

        def take(route):
            self.answer(route.request)
            held.append(route)

        return take

    def drop_elsewhere(self, page, saved):
        """Send a competing delete through the server without updating the composer's visible pin list."""
        page.evaluate("id=>api('POST /api/pins/{id}/drop',{id,body:{}})", saved)
        self.assertEqual([row["id"] for row in trash_records()], [saved])

    def test_refused_retry_does_not_forget_the_uncertain_write(self):
        """A rate limit on a retry says nothing about the first write. The next retry must recover that pin."""
        page, saved = self.uncertain_save()
        page.route("**/api/pin", lambda route: route.fulfill(status=429), times=1)
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertTrue(page.is_visible("#composer"))
        self.assertEqual(page.input_value("#note"), "Check wording")
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [saved])
        self.assertEqual(page.get_attribute(".mark:has(.nt-chip)", "data-pin"), str(saved))

    def test_a_save_whose_answer_was_lost_is_not_made_twice_after_a_reload(self):
        """The server took the pin, the answer was lost and the page was loaded again: the draft that comes back is
        that same pin, so saving it finds the pin instead of making a second one."""
        page, saved = self.uncertain_save()
        page.reload()
        page.wait_for_function("!!COMPOSE.current&&$('#note').value==='Check wording'")
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving&&!COMPOSE.current")
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [saved])
        self.assertEqual(page.evaluate("Object.keys(sessionStorage).filter(k=>k.startsWith('limnDraft'))"), [])

    def test_a_page_reloaded_while_the_save_is_out_does_not_make_the_pin_twice(self):
        """The page goes before the answer comes, with no failure said: the draft still knows the key it was sent
        with. Other words are another pin."""
        for later, pins in (("Check wording", 1), ("Check wording again", 2)):
            with self.subTest(note=later):
                page = self.open_note()
                have = len(ps.APP.snapshot_pins())
                held = []
                page.route("**/api/pin", self.hold_answer(held), times=1)
                page.click("#btn-save")
                until(page, lambda held=held: held)
                page.reload()
                page.wait_for_function("!!COMPOSE.current&&$('#note').value==='Check wording'")
                page.fill("#note", later)
                page.click("#btn-save")
                page.wait_for_function("!COMPOSE.saving&&!COMPOSE.current")
                self.assertEqual(len(ps.APP.snapshot_pins()) - have, pins)

    def test_unverified_replay_keeps_the_draft_until_a_retry_confirms_the_live_pin(self):
        """A replay identifies the pin but cannot show whether it is still live when the Trash read fails."""
        page, saved = self.uncertain_save(lose_list=True)
        self.assertTrue(page.is_visible("#composer"))
        self.assertEqual(page.locator(".nt-chip").count(), 0)
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [saved])
        self.assertEqual(page.get_attribute(".mark:has(.nt-chip)", "data-pin"), str(saved))
        self.assertFalse(page.is_visible("#composer"))

    def truncate_active_list(self, page):
        """Deliver only the opening bracket of the next HTTP 200 list response."""
        page.route(
            "**/api/pins?all=1",
            lambda route: route.fulfill(status=200, content_type="application/json", body="["),
            times=1,
        )

    def test_truncated_list_after_lost_write_reply_keeps_the_retry_on_the_same_pin(self):
        """If verification of the automatic lookup fails, an explicit retry must recover the original write."""
        page = self.open_note()
        page.route("**/api/pin", self.lose_answer, times=1)
        self.truncate_active_list(page)
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        (saved,) = ps.APP.snapshot_pins()
        self.assertTrue(page.is_visible("#composer"))
        self.assertEqual(page.input_value("#note"), "Check wording")
        self.assertEqual(page.locator(".nt-chip").count(), 0)
        retry = page.inner_text("#btn-save")
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [saved.core.id])
        self.assertTrue(retry.startswith("다시 저장"))
        self.assertEqual(page.get_attribute(".mark:has(.nt-chip)", "data-pin"), str(saved.core.id))
        self.assertFalse(page.is_visible("#composer"))

    def check_truncated_poll(self, *, restored):
        """A newer unreadable poll must not make a pre-withdrawal list count as verification of a pending retry."""
        page, saved = self.uncertain_save()
        if restored:
            self.drop_elsewhere(page, saved)
        self.assertTrue(page.evaluate("loadPins()"))
        route, active = self.hold_retry(page, "**/api/pins?all=1")
        if restored:
            page.evaluate("id=>api('POST /api/pins/{id}/restore',{id,body:{}})", saved)
        self.drop_elsewhere(page, saved)
        self.truncate_active_list(page)
        with page.expect_response("**/api/pins?all=1"):
            error = page.evaluate("pollLight().catch(error=>String(error))")
        route.fulfill(**active)
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [])
        self.assertEqual([row["id"] for row in trash_records()], [saved])
        self.check_draft_kept(page)
        self.assertIsNone(error)

    def test_truncated_poll_cannot_confirm_a_withdrawn_pin(self):
        """The old active list still contains the pin that was just withdrawn."""
        self.check_truncated_poll(restored=False)

    def test_truncated_poll_cannot_authorize_a_save_after_another_withdrawal(self):
        """The old Trash entry predates a restore and a second deletion."""
        self.check_truncated_poll(restored=True)

    def check_fresh_save(self, page, saved):
        """One explicit press after seeing the deletion creates one new pin with undo and leaves the old one in Trash."""
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual([pin.record["note"] for pin in ps.APP.snapshot_pins()], ["Check wording"])
        (fresh,) = ps.APP.snapshot_pins()
        self.assertNotEqual(fresh.core.id, saved)
        self.assertEqual([row["id"] for row in trash_records()], [saved])
        self.assertEqual(page.get_attribute(".mark:has(.nt-chip)", "data-pin"), str(fresh.core.id))
        self.assertFalse(page.is_visible("#composer"))

    def test_retry_after_observing_the_deletion_creates_a_fresh_pin(self):
        """A new press after the original entered Trash must leave one active pin. Only that pin gets undo."""
        page, saved = self.uncertain_save()
        self.drop_elsewhere(page, saved)
        self.assertTrue(page.evaluate("loadPins()"))
        self.check_fresh_save(page, saved)

    def hold_retry(self, page, path="**/api/pin"):
        """Hold a real replay or list answer from the retry while the server or connection changes."""
        pending = []
        page.route(path, lambda route: pending.append(route), times=1)
        page.click("#btn-save")
        until(page, lambda: page.evaluate("true") and pending)
        (route,) = pending
        return route, self.answer(route.request)

    def lose_list(self, page, path):
        """Let the browser detect a disconnect and fail the routed read so the viewer uses its own stored copy."""
        page.context.set_offline(True)
        page.wait_for_function("!navigator.onLine")
        page.route(path, lambda route: route.abort(), times=1)

    def check_draft_kept(self, page):
        """An unverified retry leaves the submitted text editable without a saved-pin undo."""
        page.wait_for_function("!COMPOSE.saving")
        self.assertTrue(page.is_visible("#composer"))
        self.assertEqual(page.input_value("#note"), "Check wording")
        self.assertTrue(page.inner_text("#btn-save").startswith("다시 저장"))
        self.assertEqual(page.locator(".nt-chip").count(), 0)

    def test_deletion_during_retry_keeps_the_draft_without_recreating_the_pin(self):
        """A deletion after the press wins over its delayed replay. The user can submit the draft again."""
        page, saved = self.uncertain_save()
        route, reply = self.hold_retry(page)
        self.drop_elsewhere(page, saved)
        route.fulfill(**reply)
        self.check_draft_kept(page)
        self.assertFalse(ps.APP.snapshot_pins())
        self.check_fresh_save(page, saved)

    def test_retry_cannot_recreate_a_pin_restored_and_dropped_again_during_replay(self):
        """A second deletion has the same pin number but was not the one visible at the press."""
        page, saved = self.uncertain_save()
        self.drop_elsewhere(page, saved)
        self.assertTrue(page.evaluate("loadPins()"))
        first = trash_records()[0]["rev"]
        route, reply = self.hold_retry(page)
        page.evaluate("id=>api('POST /api/pins/{id}/restore',{id,body:{}})", saved)
        self.drop_elsewhere(page, saved)
        self.assertGreater(trash_records()[0]["rev"], first)
        route.fulfill(**reply)
        self.check_draft_kept(page)
        self.assertFalse(ps.APP.snapshot_pins())
        self.check_fresh_save(page, saved)

    def split_lists(self, page, saved):
        """Withdraw the pin between the active and Trash reads so the viewer receives it in both lists."""
        route, active = self.hold_retry(page, "**/api/pins?all=1")
        self.drop_elsewhere(page, saved)
        route.fulfill(**active)
        self.check_draft_kept(page)
        self.assertFalse(ps.APP.snapshot_pins())

    def check_split_retry(self, page, saved):
        """A split view cannot authorize a replacement, even when a local action has hidden the active card."""
        page.click("#btn-save")
        until(page, "!COMPOSE.saving")
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [])
        self.assertEqual([row["id"] for row in trash_records()], [saved])
        self.check_draft_kept(page)

    def test_retry_with_the_same_pin_in_both_server_lists_cannot_recreate_it(self):
        """A withdrawal between the two reads leaves a split view. The next press must resolve it before saving."""
        page, saved = self.uncertain_save()
        self.split_lists(page, saved)
        self.check_split_retry(page, saved)
        self.check_fresh_save(page, saved)

    def test_pending_confirm_cannot_turn_split_lists_into_a_confirmed_deletion(self):
        """The review card gives way to its own undo row. A retry must keep the draft without a saved-pin chip."""
        page, saved = self.uncertain_save(clock=clock_now())
        page.evaluate("id=>api('POST /api/pins/{id}/close',{id,body:{reply:'Completed',review:true}})", saved)
        self.split_lists(page, saved)
        page.evaluate("setSide(true); toggleSection('review', true)")
        settle(page)
        clock_still(page)
        page.click('#review-pins [data-act="confirm"]')
        self.assertTrue(page.is_visible("#review-pins .nt-row"))
        self.check_split_retry(page, saved)

    def test_pending_drop_cannot_turn_split_lists_into_a_confirmed_deletion(self):
        """The open card disappears before the deletion request returns. A retry must still resolve the split."""
        page, saved = self.uncertain_save()
        self.split_lists(page, saved)
        page.evaluate("setSide(true); toggleSection('open', true)")
        settle(page)
        pending = []
        page.route(f"**/api/pins/{saved}/drop", lambda route: pending.append(route), times=1)
        page.click('#pins [data-act="drop"]')
        until(page, lambda: page.evaluate("true") and pending)
        (drop,) = pending
        try:
            self.assertFalse(page.is_visible(f'#pins .pin[data-id="{saved}"]'))
            self.check_split_retry(page, saved)
        finally:
            self.forward(drop)

    def test_lookup_cannot_confirm_a_withdrawn_pin_from_cached_trash(self):
        """The server's active list predates the withdrawal and the stored Trash list cannot reveal it."""
        page, saved = self.uncertain_save()
        page.route("**/api/pin", self.lose_answer, times=1)
        route, active = self.hold_retry(page, "**/api/pins?all=1")
        self.drop_elsewhere(page, saved)
        self.lose_list(page, "**/api/pins/dropped")
        route.fulfill(**active)
        self.check_draft_kept(page)
        self.assertIn("읽어 둔 화면", page.inner_text("body"))
        self.assertFalse(ps.APP.snapshot_pins())

    def test_retry_cannot_confirm_a_withdrawn_pin_from_cached_active_rows(self):
        """Both cached lists still show the pin as live when verification loses the connection."""
        page, saved = self.uncertain_save()
        self.assertTrue(page.evaluate("loadPins()"))
        route, reply = self.hold_retry(page)
        self.drop_elsewhere(page, saved)
        self.lose_list(page, "**/api/pins?all=1")
        route.fulfill(**reply)
        self.check_draft_kept(page)
        self.assertIn("읽어 둔 화면", page.inner_text("body"))
        self.assertFalse(ps.APP.snapshot_pins())

    def test_cached_deletion_at_press_cannot_authorize_a_fresh_save_after_reconnect(self):
        """The network returns before the press, but the last Trash list still came from storage."""
        page, saved = self.uncertain_save()
        self.drop_elsewhere(page, saved)
        self.assertTrue(page.evaluate("loadPins()"))
        self.lose_list(page, "**/api/pins/dropped")
        self.assertTrue(page.evaluate("loadPins()"))
        self.assertIn("읽어 둔 화면", page.inner_text("body"))
        page.context.set_offline(False)
        page.wait_for_function("navigator.onLine")
        page.click("#btn-save")
        self.check_draft_kept(page)
        self.assertFalse(ps.APP.snapshot_pins())
        self.check_fresh_save(page, saved)

    def test_cached_deletion_during_replay_cannot_duplicate_a_restored_pin(self):
        """The user saw a deletion, but a cache hit during verification hides a subsequent restore."""
        page, saved = self.uncertain_save()
        self.drop_elsewhere(page, saved)
        self.assertTrue(page.evaluate("loadPins()"))
        route, reply = self.hold_retry(page)
        page.evaluate("id=>api('POST /api/pins/{id}/restore',{id,body:{}})", saved)
        self.lose_list(page, "**/api/pins?all=1")
        route.fulfill(**reply)
        self.check_draft_kept(page)
        self.assertIn("읽어 둔 화면", page.inner_text("body"))
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [saved])
        page.context.set_offline(False)
        page.wait_for_function("navigator.onLine")
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual([pin.core.id for pin in ps.APP.snapshot_pins()], [saved])
        self.assertEqual(page.get_attribute(".mark:has(.nt-chip)", "data-pin"), str(saved))


class SaveIntegrity(BrowserBase):
    """Hold completed real API responses to expose changes made while a form is saving."""

    WHO = ALICE

    def setUp(self):
        """Give each flow its own pin, manuscript, server state, and browser context."""
        super().setUp()
        self.pid = add_pin(
            {"file": str(self.main), "lo": 5, "hi": 5, "page": 1, "note": "Original note"}, actor(ALICE)
        ).record["id"]

    def hold_response(self, page, path):
        """Delay the viewer-owned API adapter's first POST result to path (the URL its endpoint and options build) after the
        real server handles it."""
        page.evaluate(
            """path => {const realApi=api;let held=false;api=(endpoint,options)=>{
              const result=realApi(endpoint,options);
              const url=endpointUrl(endpoint,options.id,options.query);
              if(!held&&url===path&&endpoint.startsWith('POST ')){
                held=true;return result.then(value=>new Promise(resolve=>{
                  window.releaseSavedResponse=()=>resolve(value);
                }));
              }
              return result;
            };}""",
            path,
        )

    def wait_response(self, page):
        """Wait for an actual server result before changing the still-editable form."""
        page.wait_for_function("typeof window.releaseSavedResponse==='function'", timeout=8000)

    def release_response(self, page):
        """Let the submission finish and observe its complete UI and persisted effects."""
        page.evaluate("window.releaseSavedResponse()")
        page.wait_for_function("!COMPOSE.saving&&!EDITOR.saving", timeout=8000)
        settle(page)

    def stored_note(self):
        """Return the real persisted note, independently of the viewer's cached pin list."""
        return find_record(ps.APP.snapshot_pins(), self.pid)["note"]

    def test_create_keeps_note_typed_while_the_submission_is_pending(self):
        """A successful create saves its submitted note and retains later text as a reloadable draft."""
        page = self.open(1)
        self.open_composer(page)
        page.locator("#note").fill("Submitted note")
        self.hold_response(page, "/api/pin")
        page.evaluate("()=>{savePin();}")
        self.wait_response(page)
        page.locator("#note").fill("Submitted note with a later thought")
        self.release_response(page)
        self.assertEqual(page.locator("#note").input_value(), "Submitted note with a later thought")
        self.assertFalse(page.locator("#composer").evaluate("node=>node.hidden"))
        self.assertEqual(
            [p.record["note"] for p in ps.APP.snapshot_pins() if p.core.id != self.pid], ["Submitted note"]
        )
        page.reload()
        page.wait_for_function("DRAFT.ready&&LIGHT_TIMER", timeout=20000)
        self.assertEqual(page.locator("#note").input_value(), "Submitted note with a later thought")

    def test_create_keeps_a_kind_changed_while_the_submission_is_pending(self):
        """Changing the request kind while create is pending leaves that unsaved choice on screen."""
        page = self.open(1)
        self.open_composer(page)
        page.locator("#note").fill("Submitted note")
        self.hold_response(page, "/api/pin")
        page.evaluate("()=>{savePin();}")
        self.wait_response(page)
        page.locator('#c-kind [data-kind="question"]').click()
        self.release_response(page)
        self.assertFalse(page.locator("#composer").evaluate("node=>node.hidden"))
        self.assertEqual(page.evaluate("KIND_NEW"), "question")
        self.assertEqual(page.locator("#note").input_value(), "Submitted note")

    def test_create_without_later_edits_clears_the_saved_draft(self):
        """Unchanged submitted fields still close normally and cannot reappear on reload."""
        page = self.open(1)
        self.open_composer(page)
        page.locator("#note").fill("Only submitted note")
        self.hold_response(page, "/api/pin")
        page.evaluate("()=>{savePin();}")
        self.wait_response(page)
        self.release_response(page)
        self.assertTrue(page.locator("#composer").evaluate("node=>node.hidden"))
        self.assertEqual(page.locator("#note").input_value(), "")
        self.assertIsNone(page.evaluate("sessionStorage.getItem(draftKey(META.label,DOC))"))

    def test_edit_keeps_later_text_and_can_save_it_again(self):
        """A late edit response retains newer text and advances its baseline for the next save."""
        page = self.open(1)
        page.evaluate("id=>openEdit(id)", self.pid)
        page.locator(".e-note").fill("Submitted edit")
        self.hold_response(page, "/api/pins/%d/edit" % self.pid)
        page.evaluate("()=>{saveEdit();}")
        self.wait_response(page)
        page.locator(".e-note").fill("Submitted edit with a later thought")
        self.release_response(page)
        self.assertEqual(page.locator(".e-note").count(), 1)
        self.assertEqual(page.locator(".e-note").input_value(), "Submitted edit with a later thought")
        self.assertEqual(self.stored_note(), "Submitted edit")
        page.locator('[data-act="esave"]').click()
        page.wait_for_function("EDITOR.current===null&&!EDITOR.saving", timeout=8000)
        self.assertEqual(self.stored_note(), "Submitted edit with a later thought")

    def test_edit_keeps_a_kind_changed_while_the_submission_is_pending(self):
        """An in-flight note save cannot discard a later request-kind change on the same edit card."""
        page = self.open(1)
        page.evaluate("id=>openEdit(id)", self.pid)
        page.locator(".e-note").fill("Submitted edit")
        self.hold_response(page, "/api/pins/%d/edit" % self.pid)
        page.evaluate("()=>{saveEdit();}")
        self.wait_response(page)
        page.locator('.e-kind [data-kind="question"]').click()
        self.release_response(page)
        self.assertEqual(page.locator(".e-note").count(), 1)
        self.assertEqual(page.evaluate("EDITOR.current.kind_req"), "question")
        page.locator('[data-act="esave"]').click()
        page.wait_for_function("EDITOR.current===null&&!EDITOR.saving", timeout=8000)
        self.assertEqual(find_record(ps.APP.snapshot_pins(), self.pid)["kind_req"], "question")

    def test_closed_pin_refusal_keeps_later_note_for_an_explicit_note_only_retry(self):
        """A rival close refuses a range edit while retaining later text for a safe note-only save."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("id=>openEdit(id)", self.pid)
        page.locator(".e-note").fill("Submitted range and note")
        page.evaluate("()=>{EDITOR.current.lo=4;EDITOR.current.scope=null;renderEdit();}")
        page.evaluate(
            "async id=>await api('POST /api/pins/{id}/close',{id,body:{reply:'Remote completion'}})",
            self.pid,
        )
        self.hold_response(page, "/api/pins/%d/edit" % self.pid)
        page.evaluate("()=>{saveEdit();}")
        self.wait_response(page)
        page.locator(".e-note").fill("Submitted range and note with a later thought")
        self.release_response(page)
        self.assertEqual(page.locator(".e-note").count(), 1)
        self.assertTrue(page.locator(".e-note").is_visible())
        self.assertEqual(page.locator(".e-note").input_value(), "Submitted range and note with a later thought")
        self.assertEqual(self.stored_note(), "Original note")
        page.locator('[data-act="esave"]').click()
        page.wait_for_function("EDITOR.current===null&&!EDITOR.saving", timeout=8000)
        pin = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual(pin["note"], "Submitted range and note with a later thought")
        self.assertTrue(pin["done"])
        self.assertEqual((pin["lo"], pin["hi"]), (5, 5))

    def rival_edit(self, page, **fields):
        """Change the stored pin as another writer would, leaving this page's list and open card as they were."""
        page.evaluate(
            "([id,body])=>api('POST /api/pins/{id}/edit',{id,body})",
            [self.pid, {"base_rev": find_record(ps.APP.snapshot_pins(), self.pid)["rev"], **fields}],
        )

    def open_edit(self):
        """Open the pin's edit card on a page that reads the list only when an action does."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("id=>openEdit(id)", self.pid)
        settle(page)
        return page

    def press_save(self, page):
        """Press the card's own [저장] and wait for its answer and the redraw."""
        page.locator('[data-act="esave"]').click()
        page.wait_for_function("!EDITOR.saving", timeout=8000)
        settle(page)

    def test_a_refused_kind_change_never_writes_back_the_note_an_agent_added_to(self):
        """The person changed only the kind; saving again after the refusal keeps the agent's addition in the note."""
        page = self.open_edit()
        page.locator('.e-kind [data-kind="question"]').click()
        self.rival_edit(page, note_append="Agent addition")
        added = self.stored_note()
        self.press_save(page)
        self.assertEqual(page.locator(".e-note").input_value(), added)
        self.press_save(page)
        pin = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual((pin["note"], pin["kind_req"]), (added, "question"))
        self.assertIsNone(page.evaluate("EDITOR.current"))

    def test_a_refused_note_leaves_the_assignee_and_kind_another_writer_chose(self):
        """Only what the person changed on the card is saved over the pin that another writer handed on meanwhile."""
        ps.APP.people_directory.record(actor(BOB))
        page = self.open_edit()
        page.locator(".e-note").fill("Reworded")
        self.rival_edit(page, assignee="bob@example.com", kind_req="question")
        self.press_save(page)
        self.assertEqual(page.locator(".e-note").input_value(), "Reworded")
        self.press_save(page)
        pin = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual((pin["note"], pin["assignee"], pin["kind_req"]), ("Reworded", "bob@example.com", "question"))

    def test_a_note_typed_while_another_change_is_refused_does_not_replace_an_unseen_note(self):
        """The note was untouched when the kind was sent; words typed before the refusal came still ask first."""
        page = self.open_edit()
        page.locator('.e-kind [data-kind="question"]').click()
        self.rival_edit(page, note_append="Agent addition")
        added = self.stored_note()
        self.hold_response(page, "/api/pins/%d/edit" % self.pid)
        page.evaluate("()=>{saveEdit();}")
        self.wait_response(page)
        page.locator(".e-note").fill("Typed meanwhile")
        self.release_response(page)
        self.press_save(page)
        self.assertEqual(self.stored_note(), added)
        self.assertEqual(page.locator(".e-note").input_value(), "Typed meanwhile")
        self.assertIn("Agent addition", page.locator('[role="alert"]').filter(has_text="지금 메모").inner_text())
        page.get_by_role("button", name="내 메모로 덮어쓰기").click()
        page.wait_for_function("EDITOR.current===null&&!EDITOR.saving", timeout=8000)
        self.assertEqual(self.stored_note(), "Typed meanwhile")

    def test_an_edit_whose_answer_was_lost_is_not_blamed_on_another_writer(self):
        """Saving again after a lost answer finds the edit already stored: the card closes and no conflict is said."""
        page = self.open_edit()
        page.locator(".e-note").fill("Reworded")

        def lose(route):
            """Let the server take the edit and drop its answer."""
            self.answer(route.request)
            route.abort()

        page.route("**/api/pins/%d/edit" % self.pid, lose, times=1)
        self.press_save(page)
        self.assertEqual(page.locator(".e-note").input_value(), "Reworded")
        self.assertEqual(self.stored_note(), "Reworded")
        revision = find_record(ps.APP.snapshot_pins(), self.pid)["rev"]
        self.press_save(page)
        self.assertIsNone(page.evaluate("EDITOR.current"))
        self.assertEqual(page.locator('[role="alert"]').filter(has_text="다른").count(), 0)
        self.assertEqual(find_record(ps.APP.snapshot_pins(), self.pid)["rev"], revision)

    def test_a_pin_closed_with_a_new_note_asks_before_the_note_is_replaced(self):
        """A range change refused by a close still shows the note the other side left before writing over it."""
        page = self.open_edit()
        page.locator(".e-note").fill("My note")
        page.evaluate("()=>{EDITOR.current.lo=4;EDITOR.current.scope=null;renderEdit();}")
        self.rival_edit(page, note_append="Agent addition")
        added = self.stored_note()
        page.evaluate("id=>api('POST /api/pins/{id}/close',{id,body:{reply:'Done'}})", self.pid)
        self.press_save(page)
        self.press_save(page)
        self.assertEqual(self.stored_note(), added)
        self.assertEqual(page.locator(".e-note").input_value(), "My note")

    def test_the_banner_about_a_changed_note_is_readable_on_a_narrow_screen(self):
        """The banner that asks before a note is replaced names the other note and has a long button. In a panel too
        narrow for both the button goes under the words, which keep at least eleven letters a line; in a wide one they
        share the row."""
        for width, height, touch in ((320, 720, True), (344, 882, True), (841, 673, True), (1024, 768, True)):
            with self.subTest(width=width):
                page = self.open(1, viewport={"width": width, "height": height}, has_touch=touch)
                page.evaluate(
                    "()=>{setSide(true); bannerNote(NOTICE_HOST.LIST,LONG_NOTE,NOTICE_KIND.WARN,{label:"
                    "'내 메모로 덮어쓰기',fn(){}},{literal:true});}".replace("LONG_NOTE", repr(self.LONG_NOTE))
                )
                settle(page)
                box = page.evaluate(self.BANNER_BOXES)
                self.assertGreaterEqual(box["words"]["width"], 11 * box["em"], box)
                self.assertLessEqual(box["button"]["right"], box["banner"]["right"], box)
                if box["button"]["top"] < box["words"]["bottom"]:
                    self.assertGreaterEqual(box["button"]["left"], box["words"]["right"], box)

    LONG_NOTE = "핀 #1 메모를 저장하지 않았습니다 · 그사이 다른 곳에서 메모가 바뀌었습니다 — 지금 메모: 평균은 표 2에 맞춰 적습니다."
    BANNER_BOXES = """()=>{const banner=document.querySelector('.nt-banner'),
      box=element=>{const {left,right,top,bottom,width}=element.getBoundingClientRect(); return {left,right,top,bottom,width};};
      return {em:parseFloat(getComputedStyle(banner).fontSize),banner:box(banner),words:box(banner.querySelector('.nt-t')),
        button:box(banner.querySelector('.nt-act'))};}"""

    def suggest_then_close(self, note=None):
        """The edit card with "Suggested words" written as its suggested edit (and `note`, when given), its pin closed
        by another writer before the first [저장]."""
        page = self.open_edit()
        page.locator('.edit [data-act="sg-toggle"]').click()
        page.wait_for_function("EDITOR.current.sg.base!==null", timeout=8000)
        page.locator(".e-sg-text").fill("Suggested words")
        if note is not None:
            page.locator(".e-note").fill(note)
        page.evaluate("id=>api('POST /api/pins/{id}/close',{id,body:{reply:'Done'}})", self.pid)
        return page

    def check_suggestion_kept(self, page):
        """The card is still open with the written suggestion, and the list's banner says that it was not saved."""
        self.assertEqual(page.locator(".e-sg-text").input_value(), "Suggested words")
        self.assertIn(
            "핀 #%d 은 이미 닫혀 제안 수정을 저장하지 않았습니다" % self.pid,
            page.evaluate("Array.from(BANNERS.values(),note=>note.title).join('|')"),
        )
        self.assertNotIn("suggest", find_record(ps.APP.snapshot_pins(), self.pid))

    def test_the_note_of_a_closed_pin_saves_and_the_refused_suggestion_stays_in_the_card(self):
        """A pin closed while a note and a suggested edit were written refuses both once. The next save writes the note
        alone; the suggestion the pin does not take stays in the open card."""
        page = self.suggest_then_close(note="My note")
        self.press_save(page)
        self.assertEqual(self.stored_note(), "Original note")
        self.check_suggestion_kept(page)
        self.press_save(page)
        pin = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual((pin["note"], pin["done"]), ("My note", True))
        self.check_suggestion_kept(page)

    def test_a_suggestion_a_closed_pin_refuses_stays_until_the_pin_is_open_again(self):
        """Only the suggested edit was changed and the pin was closed meanwhile: however often it is saved the card keeps
        the text, and once the pin is open again the same [저장] stores it."""
        page = self.suggest_then_close()
        self.press_save(page)
        self.check_suggestion_kept(page)
        self.press_save(page)
        self.check_suggestion_kept(page)
        page.evaluate("id=>api('POST /api/pins/{id}/reopen',{id,body:{reply:'Not yet'}})", self.pid)
        # The card's revision is older than the reopened pin's: refused once as any rival change, then stored.
        self.press_save(page)
        self.press_save(page)
        pin = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual((pin.get("suggest") or {}).get("text"), "Suggested words")
        self.assertIsNone(page.evaluate("EDITOR.current"))

    def test_a_note_saved_on_a_pin_opened_again_takes_the_suggestion_with_it(self):
        """The pin refused note and suggestion while closed and is open again at the next [저장]: one press stores both."""
        page = self.suggest_then_close(note="My note")
        self.press_save(page)
        page.evaluate("id=>api('POST /api/pins/{id}/reopen',{id,body:{reply:'Not yet'}})", self.pid)
        page.evaluate("rev=>{EDITOR.current.base_rev=rev;}", find_record(ps.APP.snapshot_pins(), self.pid)["rev"])
        page.locator('[data-act="esave"]').click()
        page.wait_for_function("EDITOR.current===null&&!EDITOR.saving", timeout=8000)
        pin = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual((pin["note"], (pin.get("suggest") or {}).get("text")), ("My note", "Suggested words"))

    def test_edit_resaves_later_mention_choice_when_the_note_text_is_unchanged(self):
        """An ambiguous autocomplete choice made during save remains dirty even when its visible text is identical. The
        second choice replaced the text that held the first tag, so its hint went with it (docs/handbook/viewer.md §담당:
        a hint belongs to its one '@name'): the saved hints are the second choice's alone."""
        for person in (BOB, CAROL):
            ps.APP.people_directory.record(actor({**person, "Tailscale-User-Name": "Shared Reviewer"}))
        page = self.open(1)
        page.evaluate("id=>openEdit(id)", self.pid)
        page.locator(".e-note").fill("@Shared")
        page.locator('#mention-pop [data-act="mention-pick"]').filter(has_text="bob@example.com").click()
        submitted = page.locator(".e-note").input_value()
        self.hold_response(page, "/api/pins/%d/edit" % self.pid)
        page.evaluate("()=>{saveEdit();}")
        self.wait_response(page)
        page.locator(".e-note").fill("@Shared")
        page.locator('#mention-pop [data-act="mention-pick"]').filter(has_text="carol@example.com").click()
        self.assertEqual(page.locator(".e-note").input_value(), submitted)
        self.release_response(page)
        self.assertEqual(page.locator(".e-note").count(), 1)
        self.assertEqual(find_record(ps.APP.snapshot_pins(), self.pid)["mentions"], ["bob@example.com"])
        page.locator('[data-act="esave"]').click()
        page.wait_for_function("EDITOR.current===null&&!EDITOR.saving", timeout=8000)
        pin = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual(pin["note"], submitted)
        self.assertEqual(pin["mentions"], ["carol@example.com"])

    def test_opening_an_unchanged_alias_mention_does_not_write_a_new_revision(self):
        """Persisted recipients from a typed alias do not invent an unsaved autocomplete hint on opening."""
        ps.APP.people_directory.record(actor(BOB))
        page = self.open(1)
        page.evaluate(
            """async id=>{const pin=PINS.find(p=>p.id===id);
              await api('POST /api/pins/{id}/edit',{id,body:{base_rev:pin.rev,note:'Please check @bob'}});
              await loadPins();}""",
            self.pid,
        )
        before = find_record(ps.APP.snapshot_pins(), self.pid)
        self.assertEqual(before["mentions"], ["bob@example.com"])
        page.evaluate("id=>openEdit(id)", self.pid)
        page.locator('[data-act="esave"]').click()
        page.wait_for_function("EDITOR.current===null&&!EDITOR.saving", timeout=8000)
        self.assertEqual(find_record(ps.APP.snapshot_pins(), self.pid)["rev"], before["rev"])

    def test_stale_append_preserves_remote_work_and_allows_a_safe_retry_and_undo(self):
        """An append based on an old displayed revision rejects without writing or clearing the draft."""
        page = self.open(1)
        self.open_composer(page)
        page.locator("#note").fill("My appended note")
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate(
            "async id=>await api('POST /api/pins/{id}/edit',{id,body:{note_append:'Remote work'}})",
            self.pid,
        )
        remote_note = self.stored_note()
        page.evaluate("async id=>await appendToPin(id,'My appended note')", self.pid)
        settle(page)
        self.assertEqual(self.stored_note(), remote_note)
        self.assertEqual(page.locator("#note").input_value(), "My appended note")
        self.assertFalse(page.locator("#composer").evaluate("node=>node.hidden"))
        page.evaluate("async id=>await appendToPin(id,'My appended note')", self.pid)
        self.assertIn("My appended note", self.stored_note())
        page.locator('[data-act="notice-act"]').filter(has_text="되돌리기").click()
        settle(page)
        self.assertEqual(self.stored_note(), remote_note)

    def lose_append(self, page, times=1):
        """The next append reaches the server and its answer never comes back."""

        def lose(route):
            self.answer(route.request)
            route.abort()

        page.route("**/api/pins/%d/edit" % self.pid, lose, times=times)

    def test_an_append_whose_answer_was_lost_is_found_in_the_pin(self):
        """The server took the append and the answer was lost: the list read after it has the words, so the composer
        closes as after an append that was answered, and its undo takes them back."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        before = self.stored_note()
        self.open_composer(page)
        page.locator("#note").fill("Append once")
        self.lose_append(page)
        page.locator('[data-act="overlap-append"]').click()
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual(self.stored_note().count("Append once"), 1)
        self.assertTrue(page.locator("#composer").evaluate("node=>node.hidden"))
        self.assertEqual(page.evaluate("[...BANNERS.values()].filter(Boolean).length"), 0)
        page.locator('[data-act="notice-act"]').filter(has_text="되돌리기").click()
        settle(page)
        self.assertEqual(self.stored_note(), before)

    def test_an_append_pressed_again_after_a_lost_answer_is_not_written_twice(self):
        """The list could not be read either, so the failure is said and the words stay; pressed again - on the same
        page or after a reload - the pin already has them."""
        for reload in (False, True):
            with self.subTest(reload=reload):
                page = self.open(1)
                page.evaluate("clearInterval(LIGHT_TIMER)")
                words = "Append once, reload %s" % reload
                self.open_composer(page)
                page.locator("#note").fill(words)
                self.lose_append(page)
                page.route("**/api/pins?all=1", lambda route: route.abort(), times=1)
                page.locator('[data-act="overlap-append"]').click()
                page.wait_for_function("!COMPOSE.saving")
                self.assertEqual(page.locator("#note").input_value(), words)
                if reload:
                    page.reload()
                    page.wait_for_function("!!COMPOSE.current&&!!$('#note').value")
                page.evaluate("async id=>{await loadPins(); await appendToPin(id,$('#note').value.trim());}", self.pid)
                self.assertEqual(self.stored_note().count(words), 1)
                self.assertTrue(page.locator("#composer").evaluate("node=>node.hidden"))

    def test_an_append_the_browser_sent_twice_is_not_blamed_on_another_writer(self):
        """A browser sends a request again by itself when a kept connection ends with no answer: the second copy is
        refused by the first one's revision, and the pin it carries has the words."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.open_composer(page)
        page.locator("#note").fill("Append once")

        def twice(route):
            self.answer(route.request)
            route.fallback()

        page.route("**/api/pins/%d/edit" % self.pid, twice, times=1)
        page.locator('[data-act="overlap-append"]').click()
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual(self.stored_note().count("Append once"), 1)
        self.assertTrue(page.locator("#composer").evaluate("node=>node.hidden"))
        self.assertEqual(page.evaluate("[...BANNERS.values()].filter(Boolean).length"), 0)

    def test_append_keeps_note_typed_while_the_submission_is_pending(self):
        """A successful append retains later composer text without appending it implicitly."""
        page = self.open(1)
        self.open_composer(page)
        page.locator("#note").fill("Submitted append")
        self.hold_response(page, "/api/pins/%d/edit" % self.pid)
        page.evaluate("id=>{appendToPin(id,'Submitted append');}", self.pid)
        self.wait_response(page)
        page.locator("#note").fill("Submitted append with a later thought")
        self.release_response(page)
        self.assertEqual(page.locator("#note").input_value(), "Submitted append with a later thought")
        self.assertFalse(page.locator("#composer").evaluate("node=>node.hidden"))
        self.assertTrue(self.stored_note().endswith("Submitted append"))

    def test_repeated_append_and_create_submit_only_one_append(self):
        """Rapid append clicks and a create shortcut share one submission and cannot duplicate content."""
        page = self.open(1)
        self.open_composer(page)
        page.locator("#note").fill("Append once")
        self.hold_response(page, "/api/pins/%d/edit" % self.pid)
        page.locator('[data-act="overlap-append"]').click()
        self.wait_response(page)
        page.locator('[data-act="overlap-append"]').evaluate("node=>node.click()")
        page.evaluate("()=>{savePin();}")
        self.release_response(page)
        self.assertEqual(self.stored_note().count("Append once"), 1)
        self.assertEqual(len(ps.APP.snapshot_pins()), 1)


# A short manuscript: the pick's paragraph (lines 4-5, the computed answer's default rung) between others.
MANUSCRIPT = (
    "\\documentclass{article}\n\\begin{document}\n\n"
    "First line of the paragraph.\nSecond line of the paragraph.\n\n"
    "Another paragraph, one line.\n\nA third paragraph.\n\\end{document}\n"
)
PARAGRAPH = "First line of the paragraph.\nSecond line of the paragraph.\n"
# The banner of a save whose picked text is gone: what to do first, then why.
GONE = ["자리를 다시 골라 주세요", "원고가 바뀌어 고른 글을 찾지 못했습니다"]
SAID = "[...document.querySelectorAll('.nt-banner .nt-ti,.nt-banner .nt-d')].map(e=>e.innerText)"
BANNER = "[...document.querySelectorAll('.nt-banner')].map(b=>b.innerText).join('\\n')"
# The excerpt's rows as they read: each line's number and text.
EXCERPT = "[...document.querySelectorAll('#c-xp .xp-row')].map(r=>r.querySelector('.ln').textContent+' '+r.querySelector('.tx').textContent)"


class ManuscriptChangedSincePick(BrowserBase):
    """The manuscript is edited between the pick and the save: the pin goes on the text that was picked, and where that
    text is gone nothing is saved and the note waits for another pick."""

    def setUp(self):
        """BrowserBase's fresh instance with MANUSCRIPT."""
        super().setUp()
        self.main.write_text(MANUSCRIPT, encoding="utf-8")

    def picked(self, lang="ko", pins=0):
        """The viewer in lang, listing as many pins as given, with the paragraph picked, its excerpt read and a note
        typed. No poll runs, so the save meets a change this tab has not heard of."""
        page = self.open(pins, lang=lang)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.open_composer(page)
        settle(page)
        self.assertEqual(page.evaluate("[COMPOSE.current.lo,COMPOSE.current.hi]"), [4, 5])
        page.fill("#note", "Check wording")
        return page

    def rewrite(self, text):
        """The manuscript as text now."""
        self.main.write_text(text, encoding="utf-8")

    def add_above(self):
        """Two lines written above the picked paragraph."""
        self.rewrite(MANUSCRIPT.replace("\n\nFirst", "\n\nNew opening.\n\nFirst"))

    def save(self, page):
        """Press [핀 저장] and wait for its answer to be shown."""
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        settle(page)

    def saved(self):
        """The one pin the server has, as (first line, last line, note)."""
        (pin,) = ps.APP.snapshot_pins()
        rec = find_record(ps.APP.snapshot_pins(), pin.core.id)
        return rec["lo"], rec["hi"], rec["note"]

    def test_a_pin_is_saved_on_the_picked_text_where_it_stands_now(self):
        """Two lines came in above: the paragraph is at 6-7, and that is where the pin is and where the list shows it."""
        page = self.picked()
        self.add_above()
        self.save(page)
        self.assertEqual(self.saved(), (6, 7, "Check wording"))
        self.assertFalse(page.is_visible("#composer"))
        self.assertEqual(page.evaluate("OPEN_ALL.map(p=>[p.lo,p.hi])"), [[6, 7]])

    def test_a_picked_text_that_is_gone_saves_nothing_and_the_next_pick_continues_the_note(self):
        """The paragraph was taken out: the save says to pick again at its usual place, with the selection and the note
        still there. The next pick has done what it asks: the message goes and the button is [핀 저장] again. It keeps the
        note and its save goes through."""
        page = self.picked()
        self.rewrite(MANUSCRIPT.replace(PARAGRAPH, ""))
        self.save(page)
        self.assertEqual(ps.APP.snapshot_pins(), [])
        self.assertEqual(page.evaluate(SAID), GONE)
        self.assertTrue(page.is_visible("#composer"))
        self.assertEqual(page.input_value("#note"), "Check wording")
        self.assertIn("다시 저장", page.inner_text("#btn-save"))
        self.open_composer(page)
        settle(page)
        self.assertEqual(page.evaluate(BANNER), "")
        self.assertIn("핀 저장", page.inner_text("#btn-save"))
        self.assertEqual(page.input_value("#note"), "Check wording")
        lo, hi = page.evaluate("[COMPOSE.current.lo,COMPOSE.current.hi]")
        self.save(page)
        self.assertEqual(self.saved(), (lo, hi, "Check wording"))

    def test_another_failure_of_the_save_stays_through_the_next_pick(self):
        """A refusal that another pick does not answer still stands after one, so its message stays."""
        page = self.picked()
        page.route(
            "**/api/pin",
            lambda route: route.fulfill(status=403, json={"error": "저장할 수 없습니다", "reason": "read_only"}),
        )
        self.save(page)
        said = page.evaluate(BANNER)
        self.assertIn("핀 저장 실패", said)
        self.open_composer(page)
        settle(page)
        self.assertEqual(page.evaluate(BANNER), said)

    def test_a_refused_save_is_still_said_while_another_pin_is_placed_again(self):
        """Choosing a new place for another pin is not the pick the refusal asks for: the selection that could not be
        saved is still in the composer, so its message stays."""
        pin = add_pin({"file": str(self.main), "lo": 9, "hi": 9, "page": 1, "note": "n"}, actor(ALICE)).core.id
        page = self.picked(pins=1)
        self.rewrite(MANUSCRIPT.replace(PARAGRAPH, ""))
        self.save(page)
        self.assertEqual(page.evaluate(SAID), GONE)
        page.evaluate("id=>{repickFromBadge(id);pick({page:1,x0:10,y0:10,x1:200,y1:60});}", pin)
        page.wait_for_function("REPICK&&REPICK.cand", timeout=8000)
        settle(page)
        self.assertEqual(page.evaluate(SAID), GONE)

    def test_the_english_screen_says_the_text_is_gone_in_english(self):
        """The refusal at the save's usual place, on the English screen."""
        page = self.picked(lang="en")
        self.rewrite(MANUSCRIPT.replace(PARAGRAPH, ""))
        self.save(page)
        self.assertEqual(
            page.evaluate(SAID),
            ["Pick the place again", "the manuscript changed and the text you picked can't be found"],
        )

    def test_lines_read_after_the_change_are_not_shown_as_the_picked_ones(self):
        """Widening by a line asks for the next one, which the panel has not read yet. The manuscript changed since, so
        that line reads '…', not what now stands at its number; the save still goes on the text that was picked."""
        page = self.picked()
        self.assertEqual(
            page.evaluate(EXCERPT),
            ["3 ", "4 First line of the paragraph.", "5 Second line of the paragraph.", "6 "],
        )
        self.add_above()
        page.click('#c-xp [data-act="xp-to"][data-line="6"]')
        settle(page)
        self.assertEqual(
            page.evaluate(EXCERPT),
            ["3 ", "4 First line of the paragraph.", "5 Second line of the paragraph.", "6 ", "7 …"],
        )
        page.click('#c-xp [data-act="xp-drop"][data-line="6"]')
        settle(page)
        self.save(page)
        self.assertEqual(self.saved(), (6, 7, "Check wording"))

    def test_a_kept_draft_is_saved_on_the_text_it_was_picked_on(self):
        """A reload between the pick and the save: the draft that comes back still names the version it was picked in."""
        page = self.picked()
        page.evaluate("syncDraft()")
        self.add_above()
        page.reload()
        page.wait_for_function("DRAFT.ready&&!!COMPOSE.current&&!!COMPOSE.current.lo", timeout=8000)
        settle(page)
        self.assertEqual(page.input_value("#note"), "Check wording")
        self.save(page)
        self.assertEqual(self.saved(), (6, 7, "Check wording"))

    def replacing(self):
        """The viewer re-placing a pin of line 9 onto the picked paragraph, whose candidate is found; (page, pin id)."""
        pin = add_pin({"file": str(self.main), "lo": 9, "hi": 9, "page": 1, "note": "n"}, actor(ALICE)).core.id
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("async id=>{openEdit(id);await startRepick();}", pin)
        page.evaluate("LAST_POINTER='mouse'; pick({page:1,x0:10,y0:10,x1:200,y1:60})")
        page.wait_for_function("REPICK&&REPICK.cand", timeout=8000)
        settle(page)
        return page, pin

    def test_a_replaced_pin_goes_on_the_picked_text_where_it_stands_now(self):
        """The third paragraph, below the candidate, was reworded: the pin goes on the paragraph that was picked."""
        page, pin = self.replacing()
        self.rewrite(MANUSCRIPT.replace("\\end{document}", "A last line.\n\\end{document}"))
        page.evaluate("applyRepick()")
        page.wait_for_function("!REPICK", timeout=8000)
        rec = find_record(ps.APP.snapshot_pins(), pin)
        self.assertEqual((rec["lo"], rec["hi"]), (4, 5))

    def test_replacing_onto_text_that_is_gone_leaves_the_pin_and_asks_for_another_place(self):
        """The candidate's paragraph was reworded away in place, line for line, so the pin itself did not move: the pin
        stays, the re-place goes on, and its own banner says why and what to do."""
        page, pin = self.replacing()
        self.rewrite(MANUSCRIPT.replace(PARAGRAPH, "\n\n"))
        page.evaluate("applyRepick()")
        page.wait_for_function("REPICK&&!REPICK.cand", timeout=8000)
        settle(page)
        self.assertEqual(find_record(ps.APP.snapshot_pins(), pin)["lo"], 9)
        self.assertIn(GONE[1] + " — " + GONE[0], page.inner_text("#banner"))


class ComposedSyllable(BrowserBase):
    """A field in a pin card keeps the syllable an input method is composing in it when the list changes."""

    def test_a_syllable_being_composed_is_not_cut_by_someone_elses_change(self):
        """Another person's pin arrives between two keys of a syllable, in a reply and in an edit card. The syllable ends
        whole, the field keeps its focus, and the list shows the new pin once the typing rests."""
        for card in ("reply", "edit"):
            with self.subTest(card):
                pid = add_pin(
                    {"file": str(self.main), "lo": 9, "hi": 9, "page": 1, "note": "본문"}, actor(ALICE)
                ).core.id
                page = self.open(1)
                page.evaluate("clearInterval(LIGHT_TIMER)")
                page.evaluate("id=>openReply(id)" if card == "reply" else "id=>openEdit(id)", pid)
                field = page.locator("#list .reply-box textarea" if card == "reply" else "#list .e-note")
                field.fill("")
                cdp = page.context.new_cdp_session(page)
                ime_compose(cdp, "ㅎ", "하")
                arrived = add_pin(
                    {"file": str(self.main), "lo": 12, "hi": 12, "page": 1, "note": "새 핀"}, actor(BOB)
                ).core.id
                page.evaluate("loadPins()")
                ime_compose(cdp, "한")
                ime_commit(cdp, "한")
                self.assertEqual(field.input_value(), "한")
                page.wait_for_selector('#list .pin.card[data-id="%d"]' % arrived)
                self.assertEqual(field.input_value(), "한")
                self.assertTrue(field.evaluate("field=>field===document.activeElement"))


class HeldSaveKey(BrowserBase):
    """A save key kept down is one press, however often the keyboard repeats it."""

    WHO = ALICE

    def hold_pick(self, page):
        """Leave the next picks unanswered; returns the held requests."""
        held = []
        page.route("**/api/pick", lambda route: held.append(route))
        return held

    def test_a_held_key_queues_one_save_while_the_place_is_being_found(self):
        """Ctrl+Enter, or Enter on [핀 저장], held right after a drag: the save waits for the place and runs. Each repeat
        took the wait back or asked for it again, so whether the pin was saved hung on their number."""
        for name, focus, keys in (
            ("shortcut", "#sel-pop textarea", ("Control", "Enter")),
            ("button", "#sel-pop [data-act=pop-save]", ("Enter",)),
        ):
            for repeats in (1, 2):
                with self.subTest(key=name, repeats=repeats):
                    page = self.open(len(ps.APP.snapshot_pins()))
                    held = self.hold_pick(page)
                    page.evaluate("() => {const pg=$('#p1');finishRect(pg,newBox(pg),.3,.1,.6,.14);}")
                    page.wait_for_function("COMPOSE.picking")
                    page.fill("#sel-pop textarea", "누르고 있어도 한 번")
                    page.focus(focus)
                    before = len(ps.APP.snapshot_pins())
                    for key in keys:
                        page.keyboard.down(key)
                    for _ in range(repeats):
                        page.keyboard.down("Enter")
                    for key in reversed(keys):
                        page.keyboard.up(key)
                    self.assertTrue(page.evaluate("COMPOSE.pendingSave"))
                    page.unroute("**/api/pick")
                    for route in held:
                        route.fallback()
                    page.wait_for_function("!COMPOSE.saving&&!COMPOSE.current&&!COMPOSE.picking", timeout=8000)
                    self.assertEqual(len(ps.APP.snapshot_pins()), before + 1)
                    page.context.close()
