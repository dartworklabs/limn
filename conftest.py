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

Reading the test modules makes a few million objects that live as long as the run. Python's garbage collector would go
through all of them again and again, for nothing, while they are read and in every full round after: so it waits until
they are read, and then leaves them out (pytest_collection). What a test makes is collected as ever.
"""

import gc
import os
from collections.abc import Generator

import pytest
from hypothesis import HealthCheck, settings

os.environ.setdefault("LIMN_TEST_DOCKER_HOST", os.environ.get("DOCKER_HOST", ""))  # a parallel worker keeps the first
os.environ["DOCKER_HOST"] = "unix:///nonexistent/limn-tests-use-no-docker.sock"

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
