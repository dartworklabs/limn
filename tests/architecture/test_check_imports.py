"""tools/check_imports.py: every module of the package loads, and none holds a dataclass default that Python 3.11 refuses."""

import dataclasses
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import MappingProxyType, ModuleType

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "check_imports.py"
SPEC = importlib.util.spec_from_file_location("check_imports", TOOL)
assert SPEC is not None and SPEC.loader is not None
check_imports = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_imports)


def test_every_module_loads_on_every_supported_python():
    """With warnings as errors, in a process of its own: a warning today is an error of a later Python."""
    ran = subprocess.run([sys.executable, "-W", "error", str(TOOL)], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stdout + ran.stderr


def test_a_default_that_python_3_11_refuses_is_named():
    """A mapping proxy as a default is named and one that a factory makes is not. 3.11 itself refuses the class, so the
    default is put into the finished field."""

    @dataclasses.dataclass(frozen=True)
    class Bounds:
        """Two mappings, one of which is given a shared default below."""

        rows: MappingProxyType = dataclasses.field(default_factory=lambda: MappingProxyType({}))
        homes: MappingProxyType = dataclasses.field(default_factory=lambda: MappingProxyType({}))

    module = ModuleType("limn.example")
    Bounds.__module__ = module.__name__
    module.Bounds = Bounds
    assert check_imports.refused_defaults(module) == []
    dataclasses.fields(Bounds)[0].default = MappingProxyType({})
    assert check_imports.refused_defaults(module) == ["Bounds.rows"]
