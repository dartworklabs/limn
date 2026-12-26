"""Running a short command-line tool that only reads, by name: on this machine, or wherever the run routed the name.

SyncTeX and Poppler are asked many times for one drag. On a machine that runs them in a container, a new docker client
for each question costs more than the answer, so the run may register a route that keeps sessions open
(limn.builds.tex_sessions_service). Without a route a tool is started from PATH as always.
"""

import subprocess
from collections.abc import Callable, Sequence
from typing import TypeAlias

# Runs (tool, argument...) within the seconds given. Raises what subprocess.run raises for the same reasons:
# TimeoutExpired, or FileNotFoundError when the tool cannot be reached.
Route: TypeAlias = Callable[[Sequence[str], float], subprocess.CompletedProcess[bytes]]

_routes: dict[str, Route] = {}


def set_route(tools: Sequence[str], route: Route) -> None:
    """Send these tools of this process through route from now on."""
    _routes.update(dict.fromkeys(tools, route))


def drop_route(route: Route) -> None:
    """Take route away; its tools are started from PATH again. A route never set, or replaced since, changes nothing."""
    for tool in [tool for tool, current in _routes.items() if current == route]:
        del _routes[tool]


def route_of(tool: str) -> Route | None:
    """The route that tool is sent through now; None when it is started from PATH."""
    return _routes.get(tool)


def run_tool(command: Sequence[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    """What command prints and its exit status, within timeout seconds. Raises as a Route does."""
    if (route := _routes.get(command[0])) is not None:
        return route(command, timeout)
    return subprocess.run(list(command), capture_output=True, timeout=timeout, check=False)


def run_text_tool(command: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """run_tool with both outputs as text: UTF-8 whatever the machine's own encoding is, a wrong byte replaced. Poppler
    writes an emoji of a PDF's title as two surrogates, which no UTF-8 allows."""
    if (route := _routes.get(command[0])) is None:
        return subprocess.run(
            list(command), capture_output=True, encoding="utf-8", errors="replace", timeout=timeout, check=False
        )
    done = route(command, timeout)
    out, err = (raw.decode("utf-8", "replace") for raw in (done.stdout, done.stderr))
    return subprocess.CompletedProcess(list(command), done.returncode, out, err)
