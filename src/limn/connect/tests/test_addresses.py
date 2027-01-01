"""What a person, git and an agent write for a home, a paper and a repository, read into values or refused."""

import pytest
from hypothesis import given, strategies as st

from limn.connect.address_parse import BadAddress, home_address, home_of_file_name, paper_reference
from limn.connect.remote_parse import repository_of
from limn.connect.values import HomeAddress, HostName, PaperAt, PaperId, PortNumber, file_name_of

HOME = HomeAddress("https", HostName("limn.example.ts.net"), PortNumber(443))


@pytest.mark.parametrize(
    ("written", "url"),
    [
        ("https://limn.example.ts.net", "https://limn.example.ts.net"),
        ("  https://LIMN.example.ts.net/\n", "https://limn.example.ts.net"),
        ("https://limn.example.ts.net:443", "https://limn.example.ts.net"),
        ("https://limn.example.ts.net:8443/", "https://limn.example.ts.net:8443"),
        ("http://127.0.0.1:8300", "http://127.0.0.1:8300"),
        ("http://localhost", "http://localhost"),
        ("http://[::1]:8300/", "http://[::1]:8300"),
    ],
)
def test_a_home_has_one_address_however_it_is_written(written, url):
    """Case, the scheme's own port, a last slash and spaces around it make no second server of one."""
    found = home_address(written)
    assert isinstance(found, HomeAddress)
    assert found.url() == url


@pytest.mark.parametrize(
    ("written", "says"),
    [
        ("http://limn.example.ts.net", "https"),
        ("http://192.168.0.7:8300", "https"),
        ("limn.example.ts.net", "https://"),
        ("ftp://limn.example.ts.net", "https://"),
        ("https://", "https://"),
        ("https://limn.example.ts.net:0", "port"),
        ("https://limn.example.ts.net:99999", "port"),
        ("https://limn.example.ts.net/p/heat-pump/", "without"),
        ("https://limn.example.ts.net/?code=1", "without"),
        ("https://limn.example.ts.net/#x", "without"),
        ("https://limn.example\n.ts.net", "https://"),
        ("https://limn example.ts.net", "https://"),
        ("https://-x.example.ts.net", "https://"),
        ("https://[fe80::1%25eth0]", "https://"),
        ("", "https://"),
    ],
)
def test_an_address_that_is_no_home_is_refused_with_what_to_write(written, says):
    """Plain http off this machine, and anything but scheme, host and port, never gets a request."""
    refused = home_address(written)
    assert isinstance(refused, BadAddress)
    assert says in refused.why


def test_a_password_in_an_address_is_refused_and_not_repeated():
    """A message goes to a terminal and a log."""
    refused = home_address("https://alice:hunter2@limn.example.ts.net")
    assert isinstance(refused, BadAddress)
    assert "hunter2" not in refused.why


@given(st.text())
def test_any_text_is_an_address_or_a_refusal(text):
    """No text a person or an agent gives ends in an exception, and what is read writes itself back the same."""
    found = home_address(text)
    if isinstance(found, HomeAddress):
        assert home_address(found.url()) == found
    paper_reference(text)
    repository_of(text)


@given(
    st.sampled_from(["https", "http"]),
    st.sampled_from(["limn.example.ts.net", "127.0.0.1", "::1", "a_b.example.org", "localhost"]),
    st.integers(1, 65535),
)
def test_the_file_name_of_a_home_gives_the_home_back(scheme, host, port):
    """The list of connected servers is read from the names of the token files alone."""
    home = HomeAddress(scheme, HostName(host), PortNumber(port))
    if scheme == "https" or home.loopback():
        assert home_of_file_name(file_name_of(home)) == home


@pytest.mark.parametrize(
    "name", ["paper.token", ".https_a_443.token.tmp1", "https_a_443.token~", "http_a.org_80.token"]
)
def test_a_file_that_is_no_connection_names_no_home(name):
    """Another program's file, and a connection this command would not make, are not listed."""
    assert home_of_file_name(name) is None


@pytest.mark.parametrize(
    "written",
    [
        "https://limn.example.ts.net/p/heat-pump",
        "https://limn.example.ts.net/p/heat-pump/",
        "https://limn.example.ts.net/p/heat-pump/pins.md",
        "https://limn.example.ts.net/p/heat-pump/?doc=main#pin-3",
    ],
)
def test_any_address_under_a_paper_names_the_paper(written):
    """An agent gets the address as a person copied it from the browser."""
    assert paper_reference(written) == PaperAt(HOME, PaperId("heat-pump"))


def test_a_paper_is_also_named_by_its_id():
    """The short form, for one home."""
    assert paper_reference("heat-pump_2") == PaperId("heat-pump_2")


@pytest.mark.parametrize(
    "written",
    [
        "",
        "..",
        "a/b",
        "a b",
        "x" * 101,
        "https://limn.example.ts.net/",
        "https://limn.example.ts.net/p/",
        "https://limn.example.ts.net/p/../api",
        "https://limn.example.ts.net/p/a%2Fb/",
        "http://limn.example.ts.net/p/heat-pump/",
        "https://alice@limn.example.ts.net/p/heat-pump/",
    ],
)
def test_what_names_no_paper_is_refused(written):
    """The id becomes part of a request path, so nothing else may stand in its place."""
    assert isinstance(paper_reference(written), BadAddress)


@pytest.mark.parametrize(
    "remote",
    [
        "https://github.com/example/heat-pump.git",
        "https://github.com/Example/Heat-Pump/",
        "https://x-access-token:secret@github.com/example/heat-pump",
        "git@github.com:example/heat-pump.git",
        "ssh://git@github.com/example/heat-pump.git",
        "ssh://git@ssh.github.com:443/example/heat-pump.git",
        "git://github.com/example/heat-pump",
    ],
)
def test_every_way_to_write_a_github_remote_names_one_repository(remote):
    """A clone over SSH is the same repository as the one the home reads over https."""
    assert repository_of(remote) == "example/heat-pump"


@pytest.mark.parametrize(
    "remote",
    [
        "https://gitlab.com/example/heat-pump.git",
        "https://github.com.example.org/example/heat-pump",
        "git@example.org:example/heat-pump.git",
        "/srv/git/heat-pump.git",
        "https://github.com/example",
        "https://github.com/example/heat-pump/tree/main",
        "",
    ],
)
def test_a_remote_elsewhere_names_no_github_repository(remote):
    """The home lists GitHub repositories only."""
    assert repository_of(remote) is None
