"""Phase 1 : collecte, stockage et contrôle de vraies données crypto (via ccxt, données publiques).

Les sous-modules sont importés à la demande : ``copybot check-config`` ou ``copybot run``
n'ont pas à charger pandas, DuckDB ou ccxt juste parce que la commande ``data`` existe.
"""

from __future__ import annotations

import importlib
from typing import Any

_EXPORTS = {
    "CandleStore": "copybot.data.store",
    "CcxtClient": "copybot.data.exchange",
    "DataSourceError": "copybot.data.exchange",
    "ExchangeClient": "copybot.data.exchange",
    "IngestResult": "copybot.data.ingest",
    "check_availability": "copybot.data.ingest",
    "ingest_all": "copybot.data.ingest",
    "ingest_series": "copybot.data.ingest",
    "QualityIssue": "copybot.data.quality",
    "QualityReport": "copybot.data.quality",
    "check_series": "copybot.data.quality",
    "validate_raw": "copybot.data.quality",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        return getattr(importlib.import_module(_EXPORTS[name]), name)
    raise AttributeError(f"module 'copybot.data' has no attribute {name!r}")
