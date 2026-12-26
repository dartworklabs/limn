"""An access file that is there but cannot be read just now: closed while that lasts, right again without a restart, and
never taken for a file nobody has written yet (docs/handbook/operations.md §상태 파일 배치)."""

import contextlib
import errno
import io
import unittest
from pathlib import Path
from unittest import mock

from limn.security.people_store import PeopleUnreadable, load_people

from helpers import ps
from helpers_access import (
    A_LOGIN,
    ALICE,
    B_LOGIN,
    BOB,
    AccessBase,
    member_add,
    token_create,
    token_revoke,
    write_access,
)


@contextlib.contextmanager
def unreadable(name):
    """Files called `name` cannot be opened inside the block, as when the process has no file descriptor left; nothing
    about them changes on disk. Yields what the server writes to stderr meanwhile."""
    read = Path.read_text

    def read_text(path, *args, **kwargs):
        """Refuse the named file, read any other."""
        if path.name == name:
            raise OSError(errno.EMFILE, "Too many open files", str(path))
        return read(path, *args, **kwargs)

    with mock.patch.object(Path, "read_text", read_text), mock.patch("sys.stderr", new_callable=io.StringIO) as err:
        yield err


class ReadThatFailsInPassing(AccessBase):
    """The server reads each access file once per version and keeps what it read. A read that failed says nothing about
    the version, so it is not kept: the file does not have to change for its people and agents to come back."""

    def test_people_have_their_roles_again(self):
        """The owner is a viewer while people.json cannot be opened and the owner on the first request after."""
        member_add(ps.APP.C.state, B_LOGIN, "owner")
        with unreadable("people.json"):
            self.assertEqual(self.call("GET", "/api/meta", headers=BOB)[1]["me"]["role"], "viewer")
        self.assertEqual(self.call("GET", "/api/meta", headers=BOB)[1]["me"]["role"], "owner")

    def test_members_are_admitted_again(self):
        """Nobody gets in while access.json cannot be opened; a member does on the first request after."""
        member_add(ps.APP.C.state, B_LOGIN)
        write_access(ps.APP.C.access_file, True, "2026-01-02 03:04:05", B_LOGIN)
        with unreadable("access.json"):
            self.assertEqual(self.call("GET", "/api/pins", headers=BOB)[1]["reason"], "access_unreadable")
        self.assertEqual(self.call("GET", "/api/pins", headers=BOB)[0], 200)

    def test_the_refusal_says_in_its_header_that_it_is_not_about_the_person(self):
        """The browser's worker reads a refused page and a refused file by their head alone, and the page is HTML: the
        reason stands in X-Limn-Reason on both, as on an API answer. An answer that is no refusal has none."""
        opened = dict(BOB, Accept="text/html")
        for name, reason in (("access.json", "access_unreadable"), ("people.json", "people_unreadable")):
            member_add(ps.APP.C.state, B_LOGIN if name == "access.json" else A_LOGIN)
            write_access(ps.APP.C.access_file, True, "2026-01-02 03:04:05", B_LOGIN)
            with unreadable(name):
                for path, headers in (("/", opened), ("/pdf", BOB), ("/api/pins", BOB)):
                    code, _ = self.call("GET", path, headers=headers)
                    self.assertEqual((code, self.last_headers.get("x-limn-reason")), (403, reason), path)
        self.assertEqual(self.call("GET", "/", headers=opened)[0], 200)
        self.assertNotIn("x-limn-reason", self.last_headers)

    def test_tokens_are_accepted_again(self):
        """No token is accepted while tokens.json cannot be opened, which is said once however many requests come; the
        token is accepted on the first request after."""
        _, token = token_create(ps.APP.C.state, "ci")
        with unreadable("tokens.json") as err:
            for _ in range(3):
                self.assertEqual(self.call("GET", "/api/pins", token=token)[1]["reason"], "bad_token")
        self.assertEqual(err.getvalue().count("no agent token is accepted"), 1)
        self.assertEqual(self.call("GET", "/api/pins", token=token)[0], 200)


class LinkToNothing(AccessBase):
    """An access file that is a link whose target is away (a drive that is not mounted) is not an absent one: what it
    holds is unknown, so it grants nothing and nothing takes its place."""

    def away(self, path):
        """Make path a link to a file that is not there; returns path."""
        path.unlink(missing_ok=True)
        path.symlink_to(self.src.parent / "drive" / path.name)
        return path

    def test_people_json_makes_nobody_an_editor(self):
        """Without a people.json everyone is an editor; behind a dead link everyone is a viewer and the link stays,
        also after a member command, which refuses."""
        link = self.away(ps.APP.C.people_file)
        code, body = self.call("POST", "/api/pin", {}, headers=ALICE)
        self.assertEqual((code, body["reason"]), (403, "viewer_only"))
        with self.assertRaisesRegex(ValueError, "cannot read"):
            member_add(ps.APP.C.state, B_LOGIN, "owner")
        self.assertTrue(link.is_symlink())

    def test_people_json_on_a_managed_instance_names_the_file(self):
        """A member is told that the list cannot be read, not that they are not on it."""
        write_access(ps.APP.C.access_file, True, "2026-01-02 03:04:05", B_LOGIN)
        self.away(ps.APP.C.people_file)
        self.assertEqual(self.call("GET", "/api/pins", headers=BOB)[1]["reason"], "people_unreadable")

    def test_access_json_admits_nobody(self):
        """A managed instance does not open to everyone the network identifies."""
        self.away(ps.APP.C.access_file)
        code, body = self.call("GET", "/api/pins", headers=ALICE)
        self.assertEqual(code, 403)
        self.assertEqual(body["reason"], "access_unreadable")

    def test_tokens_json_is_not_replaced(self):
        """`limn token create` refuses rather than put a file with one token in the link's place, and no token is
        accepted."""
        link = self.away(ps.APP.C.tokens_file)
        with self.assertRaisesRegex(ValueError, "cannot read"):
            token_create(ps.APP.C.state, "ci")
        with self.assertRaisesRegex(ValueError, "cannot read"):
            token_revoke(ps.APP.C.state, "ci")
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.call("GET", "/api/pins", token="limn_x")[1]["reason"], "bad_token")


class StateFolderAway(AccessBase):
    """The drive that holds the whole state folder is taken away while the server runs. Then every access file is
    missing, which says as little about who may come in as a single one that is away."""

    @contextlib.contextmanager
    def drive_out(self):
        """The state folder is not there inside the block."""
        state = ps.APP.C.state
        away = state.with_name("away")
        state.rename(away)
        try:
            yield
        finally:
            away.rename(state)

    def test_a_managed_instance_admits_nobody(self):
        """A person who is not a member stays out, and a member does too."""
        write_access(ps.APP.C.access_file, True, "2026-01-02 03:04:05", B_LOGIN)
        self.assertEqual(self.call("GET", "/api/meta", headers=ALICE)[1]["reason"], "not_member")
        with self.drive_out():
            self.assertEqual(self.call("GET", "/api/meta", headers=ALICE)[1]["reason"], "access_unreadable")

    def test_nobody_is_an_editor_for_want_of_a_list(self):
        """Without a people.json everyone is an editor; without the folder it is kept in, nobody is."""
        member_add(ps.APP.C.state, B_LOGIN, "viewer")
        with self.drive_out():
            self.assertIsInstance(load_people(ps.APP.C.people_file), PeopleUnreadable)

    def test_no_token_is_accepted_or_said_to_be_gone(self):
        """The token comes back with the drive, so revoking it must not answer that there is none."""
        _, token = token_create(ps.APP.C.state, "ci")
        with self.drive_out():
            self.assertEqual(self.call("GET", "/api/pins", token=token)[1]["reason"], "bad_token")
            with self.assertRaises((ValueError, OSError)):
                token_revoke(ps.APP.C.state, "ci")


class Warnings(AccessBase):
    """A broken access file is said once per breakage."""

    def test_a_file_broken_again_after_it_was_deleted_warns_again(self):
        """Deleting access.json is how an operator gets out of a broken one; the next broken one is news."""
        path = ps.APP.C.access_file
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            for text in ("{broken", None, "{broken again"):
                if text is None:
                    path.unlink()
                else:
                    path.write_text(text, encoding="utf-8")
                self.call("GET", "/api/meta", headers=ALICE)
        self.assertEqual(err.getvalue().count("cannot read"), 2)


if __name__ == "__main__":
    unittest.main()
