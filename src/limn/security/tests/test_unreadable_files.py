"""An access file that is there but cannot be read just now: closed while that lasts and right again without a restart
(docs/handbook/operations.md §상태 파일 배치)."""

import contextlib
import errno
import io
import unittest
from pathlib import Path
from unittest import mock

from limn.security.access_store import write_access

from helpers import ps
from helpers_access import B_LOGIN, BOB, AccessBase, member_add, token_create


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

    def test_tokens_are_accepted_again(self):
        """No token is accepted while tokens.json cannot be opened, which is said once however many requests come; the
        token is accepted on the first request after."""
        _, token = token_create(ps.APP.C.state, "ci")
        with unreadable("tokens.json") as err:
            for _ in range(3):
                self.assertEqual(self.call("GET", "/api/pins", token=token)[1]["reason"], "bad_token")
        self.assertEqual(err.getvalue().count("no agent token is accepted"), 1)
        self.assertEqual(self.call("GET", "/api/pins", token=token)[0], 200)


if __name__ == "__main__":
    unittest.main()
