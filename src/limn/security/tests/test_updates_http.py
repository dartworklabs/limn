"""The settings flow uses the listener's ordinary role, origin and authority checks."""

from unittest import mock

from limn.administration import update_request_service

from helpers_access import ALICE, BOB, CAROL, AccessBase


class ViewerUpdateHttp(AccessBase):
    """Exercise grant checks through the actual HTTP guard."""

    def setUp(self):
        super().setUp()
        self.set_people(
            [
                {"login": "alice@example.com", "role": "owner", "name": "Alice"},
                {"login": "bob@example.com", "role": "viewer", "name": "Bob"},
                {"login": "carol@example.com", "role": "agent", "name": "Carol"},
            ]
        )

    def test_only_people_check_and_only_a_delegated_owner_gets_status(self):
        with mock.patch.object(update_request_service, "latest_version", return_value="9.0.0") as lookup:
            for actor in (CAROL, {}, dict(ALICE, Origin="https://wrong.example.com")):
                self.assertGreaterEqual(self.call("POST", "/api/update/check", {}, actor)[0], 400)
            lookup.assert_not_called()
            code, data = self.call("POST", "/api/update/check", {}, BOB)
            self.assertEqual(code, 200, data)
            self.assertEqual(set(data), {"status", "current", "latest"})
            self.assertEqual(data["latest"], "9.0.0")
            self.assertEqual(self.call("POST", "/api/update/apply", {"ticket": "b" * 32}, BOB)[0], 403)
            self.assertEqual(self.call("GET", "/api/update/status", headers=BOB)[0], 403)
            with mock.patch.object(update_request_service, "grant_for", return_value=None):
                self.assertEqual(self.call("GET", "/api/update/status", headers=ALICE)[0], 403)

    def test_no_client_supplied_target_or_replayed_approval(self):
        for path, body in (
            ("check", {"version": "2.0.0"}),
            ("apply", {"url": "other", "ticket": "a" * 32}),
            ("apply", {}),
            ("apply", {"ticket": 123}),
            ("check?doc=a", {}),
        ):
            self.assertEqual(self.call("POST", "/api/update/" + path, body, ALICE)[0], 400)
        self.assertEqual(
            self.call("POST", "/api/update/apply", {"ticket": "a" * 32}, ALICE), (200, {"status": "expired"})
        )

    def test_lookup_failure_is_not_a_current_release_or_a_raw_error(self):
        with mock.patch.object(update_request_service, "latest_version", side_effect=RuntimeError("private")):
            self.assertEqual(self.call("POST", "/api/update/check", {}, ALICE), (200, {"status": "unavailable"}))
