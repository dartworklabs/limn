"""How a package hands out its declared contracts: each is imported when somebody first asks for it, so importing the
package alone starts neither its routes nor its stores."""

from collections.abc import Mapping
from importlib import import_module


def load_contract(package: str, exports: Mapping[str, tuple[str, str]], name: str) -> object:
    """The contract `name` of package, for that package's module `__getattr__`. exports says for each name which module
    of the package holds it and what it is called there. AttributeError: the package declares no such contract, as for
    any missing attribute. ImportError: it declares one that its module does not hold."""
    if name not in exports:
        raise AttributeError(name)
    module, symbol = exports[name]
    contract: object = getattr(import_module(f".{module}", package), symbol, None)
    if contract is None:
        raise ImportError(f"{package}.{module} holds no {symbol}")
    return contract
