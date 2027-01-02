"""Load every module of the package with the Python that runs this file (docs/handbook/verification.md §8).

    uv run --no-project --python 3.11 python -W error tools/check_imports.py

A module that one supported Python cannot load stops the server at its start there, and the test suite runs on two versions
only. So this names each module that does not load, with what Python said. It also names, on whatever Python runs it, a
dataclass default that Python 3.11 refuses (refused_defaults), so that a newer one finds it as well. Exit 1 for either.
"""

import dataclasses
import importlib
import sys
from collections.abc import Iterator
from pathlib import Path
from types import MappingProxyType, ModuleType

SOURCE = Path(__file__).resolve().parents[1] / "src"
# Hashable from Python 3.12 on. 3.11 takes an unhashable default of a dataclass field for a mutable one and raises.
UNHASHABLE_IN_3_11 = (MappingProxyType, slice)


def module_names(source: Path) -> Iterator[str]:
    """The dotted name of every module below source/limn, in order, without tests, the vendored files and the scripts that
    run when they are loaded."""
    for path in sorted((source / "limn").rglob("*.py")):
        if path.name != "__main__.py" and not {"tests", "vendor"} & set(path.parts):
            yield ".".join(path.relative_to(source).with_suffix("").parts).removesuffix(".__init__")


def refused_defaults(module: ModuleType) -> list[str]:
    """`Class.field` for each field of module's own dataclasses whose default is of UNHASHABLE_IN_3_11."""
    return [
        "%s.%s" % (kind.__name__, field.name)
        for kind in vars(module).values()
        if isinstance(kind, type) and kind.__module__ == module.__name__ and dataclasses.is_dataclass(kind)
        for field in dataclasses.fields(kind)
        if isinstance(field.default, UNHASHABLE_IN_3_11)
    ]


def main() -> int:
    """Load the modules, print what is wrong with each and a count, and return the exit status."""
    sys.path.insert(0, str(SOURCE))
    wrong: list[str] = []
    loaded = 0
    for name in module_names(SOURCE):
        try:
            module = importlib.import_module(name)
        except Exception as error:
            wrong.append("%s: %s: %s" % (name, type(error).__name__, error))
            continue
        loaded += 1
        wrong += ["%s: Python 3.11 refuses the default of %s" % (name, field) for field in refused_defaults(module)]
    print("\n".join([*wrong, "Python %s loads %d modules" % (sys.version.split()[0], loaded)]))
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
