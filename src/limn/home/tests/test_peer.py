"""Who opened a loopback connection: the account of a socket that stands, and nobody for one that is gone or made up."""

import os
import socket
import sys
from pathlib import Path

import pytest

from limn.home.peer_service import opened_by

ROW = "   1: 0100007F:%04X 0100007F:%04X %s 00000000:00000000 00:00000000 00000000 %5d        0 %s 1 0 20 4 30 10 -1\n"
needs_table = pytest.mark.skipif(not Path("/proc/net/tcp").exists(), reason="this kernel lists no connections")


def table(folder: Path, *rows: str) -> Path:
    """A connection table with rows."""
    path = folder / "tcp"
    path.write_text("  sl  local_address rem_address   st\n" + "".join(rows), encoding="ascii")
    return path


@needs_table
def test_a_connection_of_this_account_is_its_own() -> None:
    """The real table: the account that connected, while it is connected, and nobody afterwards."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        client = socket.create_connection(server.getsockname())
        ours, peer = server.accept()
        with ours:
            assert opened_by(peer, ours.getsockname()) == os.getuid()
            client.close()
            assert opened_by(peer, ours.getsockname()) is None


@pytest.mark.skipif(sys.byteorder != "little", reason="the rows are written for a little-endian machine")
def test_only_a_standing_row_with_a_socket_counts(tmp_path: Path) -> None:
    """Root's number on a row that is closing, or has no socket, is the kernel's filler and nobody's word. Our own end of
    the connection is no answer either."""
    client, ours = ("127.0.0.1", 40000), ("127.0.0.1", 18300)
    standing = ROW % (40000, 18300, "01", 0, "991")
    assert opened_by(client, ours, table(tmp_path, standing)) == 0
    for state, inode in (("06", "0"), ("05", "991"), ("01", "0"), ("08", "0")):
        assert opened_by(client, ours, table(tmp_path, ROW % (40000, 18300, state, 0, inode))) is None
    assert opened_by(client, ours, table(tmp_path, ROW % (18300, 40000, "01", 0, "991"))) is None
    assert opened_by(client, ours, table(tmp_path)) is None
    assert opened_by(client, ours, tmp_path / "absent") is None
