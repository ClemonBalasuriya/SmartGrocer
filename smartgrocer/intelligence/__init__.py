"""SmartGrocer intelligence layer - research and recommendations. See
smartgrocer/layers.py and docs/ARCHITECTURE.md.

New 3.1 modules live here (segments, personal_offers, anomalies,
supplier_prices); the published research modules stay in smartgrocer/ and
are reachable here too: `from smartgrocer.intelligence import forecasting`.
Loaded on first use (forecasting pulls in statsmodels, which is slow)."""

import importlib

from ..layers import INTELLIGENCE as _MODULES

__all__ = [m.split(".")[-1] for m in _MODULES]


def __getattr__(name):
    for m in _MODULES:
        if m.split(".")[-1] == name:
            return importlib.import_module(f"smartgrocer.{m}")
    raise AttributeError(name)
