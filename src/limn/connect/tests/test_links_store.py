"""The tokens of connected homes on disk: who may read them, and that nothing else is touched."""

import os
import stat

import pytest

from limn.connect.links_store import Links, Unusable
from limn.connect.values import AgentToken, HomeAddress, HostName, PortNumber, TokenText
from limn.platform.private_token import NoTokenFile, RefusedTokenFile, StoredToken

HOME = HomeAddress("https", HostName("limn.example.ts.net"), PortNumber(443))
OTHER = HomeAddress("https", HostName("limn.example.ts.net"), PortNumber(8443))
FIRST, SECOND = (AgentToken(TokenText("limn_" + letter * 43)) for letter in "ab")


@pytest.fixture
def links(tmp_path):
    """A configuration folder that does not exist yet, under a umask that hides nothing."""
    before = os.umask(0)
    yield Links(tmp_path / "config" / "limn")
    os.umask(before)


def mode(path) -> int:
    """The permission bits of a path."""
    return stat.S_IMODE(path.stat().st_mode)


def test_a_token_is_kept_where_only_this_account_reads_it(links):
    """Even when the umask would leave everything open."""
    assert links.prepare() is None
    links.keep(HOME, FIRST)
    path = links.path(HOME)
    assert (mode(path), mode(path.parent), mode(path.parent.parent)) == (0o600, 0o700, 0o700)
    assert links.read(HOME) == StoredToken(FIRST.text)
    assert [one.name for one in path.parent.iterdir()] == [path.name]


def test_homes_are_apart_and_connecting_again_replaces(links):
    """Two ports of one host are two servers."""
    assert links.prepare() is None
    links.keep(HOME, FIRST)
    links.keep(OTHER, SECOND)
    links.keep(HOME, SECOND)
    assert links.homes() == (HOME, OTHER)
    assert links.read(HOME) == StoredToken(SECOND.text)


def test_a_forgotten_home_is_gone_and_the_other_stays(links):
    """Forgetting twice is no error, and says that nothing was there."""
    assert links.prepare() is None
    links.keep(HOME, FIRST)
    links.keep(OTHER, SECOND)
    assert links.forget(HOME) is True
    assert links.forget(HOME) is False
    assert links.homes() == (OTHER,)
    assert links.read(HOME) == NoTokenFile()


def test_before_the_first_connection_there_is_nothing(links):
    """Reading makes no folder."""
    assert links.homes() == ()
    assert links.read(HOME) == NoTokenFile()
    assert links.forget(HOME) is False
    assert not links.path(HOME).parent.exists()


def test_a_folder_others_can_enter_or_a_link_is_not_used(links, tmp_path):
    """Whoever can write the folder could put a file of their own in it."""
    folder = links.path(HOME).parent
    folder.mkdir(parents=True, mode=0o755)
    refused = links.prepare()
    assert isinstance(refused, Unusable)
    assert "chmod 700" in refused.why
    folder.rmdir()
    (tmp_path / "elsewhere").mkdir(mode=0o700)
    folder.symlink_to(tmp_path / "elsewhere")
    assert isinstance(links.prepare(), Unusable)
    folder.unlink()
    folder.write_text("")
    with pytest.raises(FileExistsError):
        links.prepare()


def test_a_token_file_others_can_read_is_refused(links):
    """The same rule as for the token file of an instance."""
    assert links.prepare() is None
    links.keep(HOME, FIRST)
    links.path(HOME).chmod(0o644)
    refused = links.read(HOME)
    assert isinstance(refused, RefusedTokenFile)
    assert FIRST.text not in refused.why


def test_what_an_ended_command_left_goes_with_the_connection(links):
    """A half-written file holds the token as well."""
    assert links.prepare() is None
    links.keep(HOME, FIRST)
    left = links.path(HOME).with_name(".%s.tmp%d.1" % (links.path(HOME).name, 2**22 + 1))
    left.write_text(FIRST.text)
    links.forget(HOME)
    assert list(left.parent.iterdir()) == []
