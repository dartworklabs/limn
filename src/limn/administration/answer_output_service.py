"""Print what a command was run for, and know whether it arrived."""

import os
import sys


def hand_over(text: str) -> None:
    """Print text on stdout and see it out of this process. OSError when it could not go: stdout is closed, the reader is
    gone or the disk is full. Python would try once more at its end and turn the exit status into 120, so the rest goes
    nowhere."""
    if sys.stdout is None:  # print would take the text without an error
        raise OSError("stdout is closed")
    try:
        print(text, flush=True)
    except OSError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        raise
