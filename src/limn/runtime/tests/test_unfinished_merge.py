"""A merge that does not end, such as one whose filter fetches large files, holds the end of the server up once, and no
longer than MERGE_ENDS_S.

Run: uv run pytest -q src/limn/runtime/tests/test_unfinished_merge.py
"""

import signal
import threading
import time

import pytest

from limn.runtime import resources
from limn.runtime.resources import RuntimeResources


@pytest.fixture
def runtime():
    """A process's resources without the features' own, which nothing here asks."""
    return RuntimeResources(*([None] * 11))


def test_a_merge_that_outlasts_the_wait_is_waited_for_once(runtime):
    """The end of a server asks twice, as its resources stop and before the process goes: the second time it knows."""
    writes, ended = threading.Event(), threading.Event()

    def merge() -> None:
        """A pull at work in the watch's thread."""
        with runtime.writing_checkout():
            writes.set()
            ended.wait(30)

    pull = threading.Thread(target=merge)
    pull.start()
    try:
        assert writes.wait(10)
        runtime.finish_merge(0.01)
        begun = time.monotonic()
        runtime.finish_merge(20)
        assert time.monotonic() - begun < 5
    finally:
        ended.set()
        pull.join(10)


def test_a_signal_waits_for_a_merge_in_the_main_thread_no_longer_than_the_server_does(runtime, monkeypatch):
    """A run with one document pulls in the thread that answers signals: one request to stop is enough there too."""
    monkeypatch.setattr(resources, "MERGE_ENDS_S", 0.05)
    said = []
    before = signal.signal(signal.SIGTERM, lambda *_: said.append("answered"))
    try:
        with runtime.writing_checkout():
            signal.raise_signal(signal.SIGTERM)
            assert said == []
            time.sleep(0.5)
            said.append("merged")
    finally:
        signal.signal(signal.SIGTERM, before)
    assert said == ["answered", "merged"]
