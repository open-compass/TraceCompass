from __future__ import annotations

import importlib
import pkgutil
from collections import OrderedDict
from typing import Iterable, TypeVar

from .base import BaseAnalyzer

AnalyzerClass = type[BaseAnalyzer]
T = TypeVar("T", bound=AnalyzerClass)

# Insertion order is preserved, which also makes output ordering deterministic.
_REGISTRY: "OrderedDict[str, AnalyzerClass]" = OrderedDict()


def register(cls: T) -> T:
    """Register an Analyzer class.

    Usage::

        @register
        class MyAnalyzer(BaseAnalyzer):
            ...

    Only classes explicitly decorated with ``@register`` are executed.
    """
    if not isinstance(cls, type) or not issubclass(cls, BaseAnalyzer):
        raise TypeError("@register can only be used on BaseAnalyzer subclasses")

    # Instantiate once only to resolve an optional custom ``name`` attribute.
    analyzer_name = cls().analyzer_name
    previous = _REGISTRY.get(analyzer_name)
    if previous is not None and previous is not cls:
        raise ValueError(
            f"Analyzer name already registered: {analyzer_name} "
            f"({previous.__module__}.{previous.__name__} vs {cls.__module__}.{cls.__name__})"
        )

    _REGISTRY[analyzer_name] = cls
    return cls


def discover(package_name: str = "analyzers") -> None:
    """Import all modules below a package so their @register decorators run."""
    package = importlib.import_module(package_name)
    package_path = getattr(package, "__path__", None)
    if package_path is None:
        raise ValueError(f"{package_name!r} is not a package")

    prefix = package.__name__ + "."
    skip = {f"{package.__name__}.base", f"{package.__name__}.registry"}

    for module_info in pkgutil.walk_packages(package_path, prefix):
        if module_info.name in skip:
            continue
        importlib.import_module(module_info.name)


def import_plugins(module_names: Iterable[str]) -> None:
    """Import additional plugin modules outside the default analyzers package."""
    for module_name in module_names:
        importlib.import_module(module_name)


def registered_names() -> list[str]:
    return list(_REGISTRY)


def get_analyzer_classes(names: Iterable[str] | None = None) -> list[AnalyzerClass]:
    if names is None:
        return list(_REGISTRY.values())

    selected: list[AnalyzerClass] = []
    for name in names:
        try:
            selected.append(_REGISTRY[name])
        except KeyError as exc:
            available = ", ".join(_REGISTRY) or "<none>"
            raise KeyError(f"Unknown Analyzer {name!r}. Available: {available}") from exc
    return selected


def get_analyzers(names: Iterable[str] | None = None) -> list[BaseAnalyzer]:
    return [cls() for cls in get_analyzer_classes(names)]
