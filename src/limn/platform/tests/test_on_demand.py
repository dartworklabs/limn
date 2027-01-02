"""load_contract: how every package hands out its declared contracts (limn.platform.on_demand)."""

import subprocess
import sys

import pytest

from limn.platform import values
from limn.platform.on_demand import load_contract

EXPORTS = {"whole": ("values", "is_int"), "gone": ("values", "no_such_name"), "lost": ("no_such_module", "x")}


def test_a_declared_name_gives_what_its_module_holds() -> None:
    """The contract is the module's own object, under the name the package declares."""
    assert load_contract("limn.platform", EXPORTS, "whole") is values.is_int


def test_an_undeclared_name_is_a_missing_attribute() -> None:
    """AttributeError, so hasattr() and `from package import name` answer as for any package."""
    with pytest.raises(AttributeError, match="secret"):
        load_contract("limn.platform", EXPORTS, "secret")


@pytest.mark.parametrize("name", ["gone", "lost"])
def test_a_declared_name_nobody_holds_is_an_import_error(name: str) -> None:
    """A slip in a package's table is told as one, not as an attribute that is None."""
    with pytest.raises(ImportError):
        load_contract("limn.platform", EXPORTS, name)


def test_importing_a_package_starts_none_of_its_modules() -> None:
    """limn.pins, limn.builds and limn.administration alone load no module of theirs; the first name asked for does."""
    code = (
        "import sys, limn.pins, limn.builds, limn.administration as a\n"
        "mine = lambda: [m for m in sys.modules if m.startswith(('limn.pins.', 'limn.builds.', 'limn.administration.'))]\n"
        "assert not mine(), mine()\n"
        "a.CliError\n"
        "assert 'limn.administration.instance_config_store' in mine()\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
