"""What the server prints may be lost and raises for nobody (limn.platform.lasting_output).

Run: uv run pytest -q src/limn/platform/tests/test_lasting_output.py
"""

import errno
import io
import sys

from limn.platform.lasting_output import LastingOutput, lasting_output


class Disk(io.StringIO):
    """A log file whose disk is full while `full` is set."""

    full = False

    def write(self, text):
        """As a file: the text is written, or the system says that there is no room."""
        if self.full:
            raise OSError(errno.ENOSPC, "No space left on device")
        return super().write(text)


def test_output_goes_on_once_there_is_room_again():
    """What is printed while the disk is full is dropped without an error; what comes before and after is written."""
    disk = Disk()
    out = LastingOutput(disk)
    print("before", file=out, flush=True)
    disk.full = True
    print("lost", file=out, flush=True)
    disk.full = False
    print("after", file=out, flush=True)
    assert disk.getvalue() == "before\nafter\n"


def test_a_closed_stream_and_no_stream_take_nothing():
    """A stream closed since, and a descriptor closed before the program began (None), raise for no print or flush."""
    closed = io.StringIO()
    closed.close()
    for stream in (closed, None):
        print("lost", file=LastingOutput(stream), flush=True)


def test_the_streams_are_the_programs_own_again_afterwards(capsys):
    """Inside the block a print goes to the same places; after it both names are what they were."""
    before = sys.stdout, sys.stderr
    with lasting_output():
        print("to out")
        print("to err", file=sys.stderr)
        assert isinstance(sys.stdout, LastingOutput) and isinstance(sys.stderr, LastingOutput)
    assert (sys.stdout, sys.stderr) == before
    assert tuple(capsys.readouterr()) == ("to out\n", "to err\n")
