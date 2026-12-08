"""Accès aux plateformes crypto via ccxt, en lecture seule (données publiques).

- ``enableRateLimit=True`` : ccxt espace lui-même les requêtes selon les limites de la plateforme.
- Aucune clé d'API n'est transmise : l'historique des cours est public. Le client refuse
  même de démarrer si une clé est présente (garde-fou contre une mauvaise configuration).
- Erreurs réseau, limite de requêtes dépassée, plateforme indisponible : nouvelles
  tentatives espacées de façon exponentielle (1 s, 2 s, 4 s… plafonné à 60 s).
- Autres erreurs (paire inconnue, paramètre refusé) : arrêt immédiat avec un message clair.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any, Protocol

# Cloud (GitHub Actions) : les serveurs américains reçoivent une erreur 451 sur api.binance.com.
# Binance publie une adresse réservée aux données publiques (mêmes bougies, aucun compte possible) :
# https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only
MARKET_DATA_ENV = "COPYBOT_BINANCE_MARKET_DATA"
MARKET_DATA_HOST = "https://data-api.binance.vision"


def use_market_data_host(exchange: Any) -> None:
    """Binance au comptant via l'adresse « données publiques seulement » (aucun appel privé possible)."""
    api = exchange.urls["api"]
    for key in ("public", "v1"):
        api[key] = api[key].replace("https://api.binance.com", MARKET_DATA_HOST)
    exchange.options["fetchMarkets"] = {**exchange.options.get("fetchMarkets", {}), "types": ["spot"]}


class DataSourceError(RuntimeError):
    """Erreur définitive de la source de données (après les éventuelles nouvelles tentatives)."""


class ExchangeClient(Protocol):
    id: str

    def fetch_ohlcv(self, symbol: str, timeframe: str, since: int, limit: int) -> list[list[Any]]: ...

    def symbols(self) -> set[str]: ...

    def timeframes(self) -> set[str]: ...


class CcxtClient:
    def __init__(
        self,
        exchange_id: str,
        *,
        max_retries: int = 5,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
        ccxt_module: Any = None,
    ) -> None:
        if ccxt_module is None:
            try:
                import ccxt as ccxt_module  # noqa: PLC0415
            except ImportError as exc:  # pragma: no cover - dépend de l'installation
                raise DataSourceError('ccxt n\'est pas installé : pip install -e ".[data]"') from exc
        self.ccxt = ccxt_module
        cls = getattr(ccxt_module, exchange_id, None)
        if cls is None or not isinstance(cls, type):
            raise DataSourceError(f"plateforme ccxt inconnue : {exchange_id!r}")
        # Lecture seule : aucune clé, limitation de débit activée.
        self.exchange = cls({"enableRateLimit": True})
        if getattr(self.exchange, "apiKey", None) or getattr(self.exchange, "secret", None):
            raise DataSourceError("une clé d'API est configurée : la collecte de données doit rester publique")
        if exchange_id == "binance" and os.environ.get(MARKET_DATA_ENV) == "1":
            use_market_data_host(self.exchange)
        self.id = exchange_id
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.sleep = sleep
        self._markets: dict[str, Any] | None = None

    # ------------------------------------------------------------------ #

    def _call(self, what: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        retryable = getattr(self.ccxt, "NetworkError", ())  # inclut RateLimitExceeded, DDoSProtection…
        base_error = getattr(self.ccxt, "BaseError", Exception)
        attempt = 0
        while True:
            try:
                return fn(*args, **kwargs)
            except retryable as exc:
                if attempt >= self.max_retries:
                    raise DataSourceError(
                        f"{self.id} : {what} toujours en échec après {attempt + 1} essais "
                        f"({type(exc).__name__} : {exc})"
                    ) from exc
                delay = min(self.base_delay * 2**attempt, self.max_delay)
                self.sleep(delay)
                attempt += 1
            except base_error as exc:
                raise DataSourceError(f"{self.id} : {what} refusé ({type(exc).__name__} : {exc})") from exc

    def _load_markets(self) -> dict[str, Any]:
        if self._markets is None:
            self._markets = self._call("chargement des marchés", self.exchange.load_markets)
        return self._markets

    def symbols(self) -> set[str]:
        return set(self._load_markets())

    def timeframes(self) -> set[str]:
        return set((getattr(self.exchange, "timeframes", None) or {}).keys())

    def spot_symbol(self, symbol: str) -> bool:
        market = self._load_markets().get(symbol) or {}
        return bool(market.get("spot", market.get("type") == "spot"))

    def fetch_ohlcv(self, symbol: str, timeframe: str, since: int, limit: int) -> list[list[Any]]:
        has = getattr(self.exchange, "has", {}) or {}
        if has.get("fetchOHLCV") is False:
            raise DataSourceError(f"{self.id} ne fournit pas d'historique de bougies (fetchOHLCV)")
        return self._call(f"bougies {symbol} {timeframe}", self.exchange.fetch_ohlcv, symbol, timeframe, since, limit)
