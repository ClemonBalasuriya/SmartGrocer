"""SmartGrocer management layer - see smartgrocer/layers.py and docs/ARCHITECTURE.md.

Modules are loaded on first use: `from smartgrocer.management import <name>`."""

import importlib

from ..layers import MANAGEMENT as _MODULES

__all__ = [m.split(".")[-1] for m in _MODULES]


def __getattr__(name):
    for m in _MODULES:
        if m.split(".")[-1] == name:
            return importlib.import_module(f"smartgrocer.{m}")
    raise AttributeError(name)
