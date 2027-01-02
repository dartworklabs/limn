"""What every test run shares: no property test fails for taking long, no server a test starts reaches Docker, and a run
can be one part of a split suite.

Hypothesis fails an example past 200 ms (deadline) and a run whose input generation is slow (the too_slow health check). Both
read the wall clock, and neither is what a property says: on a busy machine a pure function failed at 539 ms. A hang is still
caught, by CI's job limits and faulthandler_timeout (docs/handbook/verification.md §검증 시간과 병렬 실행).

`limn serve` runs TeX in containers when it finds Docker and no latexmk, as on CI's runners. A test's server would then make
a gigabyte image, or build with a TeX the test did not give it. So DOCKER_HOST names no daemon for the tests and every
process they start; test_tex_container.py and test_office_container.py put back what LIMN_TEST_DOCKER_HOST kept (empty:
it was not set).

`--shard i/n` (tests/support/helpers_shards.py) runs part i of n of the selected tests; CI splits the browser suite with it.

A run started in the background by a script (`pytest &`, `nohup`) ignores Ctrl+C and a closed terminal, and so would every
server the tests start: the tests that end one with such a signal would fail, and leave it running for the tests after them.
Such a run goes on ignoring them, by a handler that does nothing: a program that it starts does not inherit that.

The LIMN_* settings of the person who runs the tests (a token, an instance's address, a folder) are left out too: the
programs the tests start would follow them. What is there for the tests stays (_FOR_TESTS).

The server writes the cause of a failure once in its life. The tests of one worker share that life, so each begins with
nothing written (nothing_written_yet): else a test that reads a warning would miss it when an earlier one had brought about
the same cause.

Reading the test modules makes a few million objects that live as long as the run. Python's garbage collector would go
through all of them again and again, for nothing, while they are read and in every full round after: so it waits until
they are read, and then leaves them out (pytest_collection). What a test makes is collected as ever.
"""

import gc
import os
import signal
from collections.abc import Generator

import pytest
from hypothesis import HealthCheck, settings

from limn.platform.diagnostics import diagnostics

_FOR_TESTS = ("LIMN_TEST_", "LIMN_CHROMIUM", "LIMN_CSP_LOG", "LIMN_RECORD_SNAPSHOT")
for _name in [name for name in os.environ if name.startswith("LIMN_") and not name.startswith(_FOR_TESTS)]:
    del os.environ[_name]

os.environ.setdefault("LIMN_TEST_DOCKER_HOST", os.environ.get("DOCKER_HOST", ""))  # a parallel worker keeps the first
os.environ["DOCKER_HOST"] = "unix:///nonexistent/limn-tests-use-no-docker.sock"

for _number in (signal.SIGINT, signal.SIGHUP):
    # A parallel worker is such a program too: the variable tells it what the run before it ignored.
    _ignored = "LIMN_TEST_IGNORES_%d" % _number
    if signal.getsignal(_number) is signal.SIG_IGN or _ignored in os.environ:
        os.environ[_ignored] = "1"
        signal.signal(_number, lambda _signal, _frame: None)

pytest_plugins = ["helpers_shards", "helpers_csp"]

settings.register_profile("limn", deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile("limn")


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_collection() -> Generator[None, object, object]:
    """Read the test modules without the garbage collector, and take what they left out of its later rounds. A second
    run in the same process (tests/architecture/test_ci_shards.py) first gives back what the one before it left."""
    gc.unfreeze()
    gc.disable()
    try:
        return (yield)
    finally:
        gc.collect()
        gc.freeze()
        gc.enable()


@pytest.fixture(autouse=True)
def nothing_written_yet() -> None:
    """Forget which causes of a failure this process has written."""
    diagnostics._seen.clear()
