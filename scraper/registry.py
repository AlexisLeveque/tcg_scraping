"""Scraper registry + auto-discovery.

Each site module decorates its class with :func:`register`. Importing the
``sites`` package walks every module in it (see ``sites/__init__.py``) so simply
dropping a new file into ``sites/`` makes its scraper available — no manual
imports anywhere.
"""

from __future__ import annotations

import importlib
import pkgutil

from .base import BaseScraper

_REGISTRY: dict[str, type[BaseScraper]] = {}


def register(cls: type[BaseScraper]) -> type[BaseScraper]:
    """Class decorator: add a scraper to the registry, keyed by ``cls.name``."""
    if not cls.name:
        raise ValueError(f"{cls.__name__} must define a non-empty `name`")
    if cls.name in _REGISTRY and _REGISTRY[cls.name] is not cls:
        raise ValueError(f"Duplicate scraper name: {cls.name!r}")
    _REGISTRY[cls.name] = cls
    return cls


def discover() -> None:
    """Import every module in the ``sites`` package so registrations run."""
    import sites  # local import to avoid a hard dependency at import time

    for mod in pkgutil.iter_modules(sites.__path__):
        if not mod.name.startswith("_"):
            importlib.import_module(f"sites.{mod.name}")


def all_scrapers() -> dict[str, type[BaseScraper]]:
    discover()
    return dict(_REGISTRY)


def get_enabled(names: list[str]) -> list[type[BaseScraper]]:
    """Return scraper classes for ``names`` (in order), erroring on unknown ids."""
    discover()
    missing = [n for n in names if n not in _REGISTRY]
    if missing:
        known = ", ".join(sorted(_REGISTRY)) or "(none)"
        raise KeyError(f"Unknown site(s): {', '.join(missing)}. Registered: {known}")
    return [_REGISTRY[n] for n in names]
