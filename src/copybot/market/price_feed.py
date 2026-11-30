"""Prix de marché simulés, sous forme de barres OHLC (ouverture, haut, bas, clôture).

Convention de temps : ``Bar.time`` est l'heure de **clôture** de la barre. Une
barre couvre l'intervalle ``(time - durée, time]``.
- ``price_at(symbol, t)`` = clôture de la dernière barre terminée à ``t``.
- Un saut de prix (gap) se voit quand ``open`` d'une barre est loin de la
  clôture précédente : c'est ce qui permet de tester un stop-loss exécuté à un
  prix pire que prévu.

Deux sources :
- ``SyntheticPriceFeed`` : marche aléatoire géométrique avec sauts occasionnels,
  entièrement déterminée par la graine (même graine = mêmes prix).
- ``CsvPriceFeed`` : fichier ``time,symbol,open,high,low,close``.
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import math
import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from copybot.models import normalize_symbol

CENT = Decimal("0.01")


@dataclass(frozen=True)
class Bar:
    symbol: str
    time: datetime  # heure de clôture
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    def __post_init__(self) -> None:
        if self.time.tzinfo is None:
            raise ValueError("barre sans fuseau horaire")
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError(f"prix non positif dans la barre {self.symbol} {self.time}")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError(f"barre incohérente (haut/bas) {self.symbol} {self.time}")


class BarPriceFeed:
    """Base : stocke les barres triées par symbole et répond aux requêtes."""

    def __init__(self, bars: Iterable[Bar]) -> None:
        by_symbol: dict[str, list[Bar]] = {}
        for bar in bars:
            by_symbol.setdefault(bar.symbol, []).append(bar)
        self._bars = {s: sorted(b, key=lambda x: x.time) for s, b in by_symbol.items()}
        self._times = {s: [b.time for b in bars] for s, bars in self._bars.items()}
        for s, times in self._times.items():
            if len(set(times)) != len(times):
                raise ValueError(f"barres en double pour {s}")

    @property
    def symbols(self) -> list[str]:
        return sorted(self._bars)

    def bars(self, symbol: str) -> list[Bar]:
        """Toutes les barres d'un symbole, dans l'ordre chronologique."""
        return list(self._bars.get(symbol, []))

    def bar_at(self, symbol: str, t: datetime) -> Bar | None:
        """Dernière barre terminée à l'instant ``t`` (None si aucune)."""
        times = self._times.get(symbol)
        if not times:
            return None
        i = bisect.bisect_right(times, t) - 1
        return self._bars[symbol][i] if i >= 0 else None

    def price_at(self, symbol: str, t: datetime) -> Decimal | None:
        bar = self.bar_at(symbol, t)
        return None if bar is None else bar.close

    def bars_between(self, symbol: str, after: datetime, until: datetime) -> list[Bar]:
        """Barres dont la clôture est dans ``(after, until]``."""
        times = self._times.get(symbol)
        if not times:
            return []
        lo = bisect.bisect_right(times, after)
        hi = bisect.bisect_right(times, until)
        return self._bars[symbol][lo:hi]

    def all_times(self) -> list[datetime]:
        return sorted({t for times in self._times.values() for t in times})


class SyntheticPriceFeed(BarPriceFeed):
    def __init__(
        self,
        symbols: Iterable[str],
        start: datetime,
        *,
        seed: int,
        bar_minutes: int = 60,
        horizon_days: int = 180,
        annual_drift: float = 0.08,
        annual_volatility: float = 0.30,
        gap_probability: float = 0.01,
        gap_max_pct: float = 8.0,
        initial_prices: Mapping[str, Decimal] | None = None,
        default_initial_price: Decimal = Decimal(100),
        substeps: int = 4,
    ) -> None:
        initial_prices = {normalize_symbol(k): v for k, v in (initial_prices or {}).items()}
        n_bars = horizon_days * 24 * 60 // bar_minutes
        step = timedelta(minutes=bar_minutes)
        dt = bar_minutes / (365 * 24 * 60) / substeps
        mu, sigma = annual_drift, annual_volatility
        drift = (mu - 0.5 * sigma**2) * dt
        vol = sigma * math.sqrt(dt)

        bars: list[Bar] = []
        for symbol in (normalize_symbol(s) for s in symbols):
            # Un générateur par symbole, dérivé de (graine, symbole) : les prix d'un
            # symbole ne changent pas si on ajoute ou retire d'autres symboles.
            rng = random.Random(_symbol_seed(seed, symbol))
            price = float(initial_prices.get(symbol, default_initial_price))
            p0 = _q(price)
            bars.append(Bar(symbol, start, p0, p0, p0, p0))
            for k in range(1, n_bars + 1):
                o = price
                if gap_probability and rng.random() < gap_probability:
                    o = price * (1 + rng.uniform(-gap_max_pct, gap_max_pct) / 100)
                path = [o]
                for _ in range(substeps):
                    path.append(path[-1] * math.exp(drift + vol * rng.gauss(0, 1)))
                op, cl = _q(o), _q(path[-1])
                hi, lo = _q(max(path)), _q(min(path))
                bars.append(Bar(symbol, start + k * step, op, max(hi, op, cl), min(lo, op, cl), cl))
                price = path[-1]
        super().__init__(bars)

    @classmethod
    def from_settings(cls, settings) -> SyntheticPriceFeed:
        m = settings.market
        return cls(
            settings.risk.symbol_whitelist,
            settings.simulation.start,
            seed=settings.simulation.seed,
            bar_minutes=m.bar_minutes,
            horizon_days=m.horizon_days,
            annual_drift=float(m.annual_drift),
            annual_volatility=float(m.annual_volatility),
            gap_probability=float(m.gap_probability),
            gap_max_pct=float(m.gap_max_pct),
            initial_prices=m.initial_prices,
            default_initial_price=m.default_initial_price,
        )


class CsvPriceFeed(BarPriceFeed):
    COLUMNS = ("time", "symbol", "open", "high", "low", "close")

    def __init__(self, path: str | Path) -> None:
        path = Path(path)
        bars: list[Bar] = []
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            missing = set(self.COLUMNS) - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{path.name} : colonnes manquantes {sorted(missing)}")
            for line, row in enumerate(reader, start=2):
                try:
                    t = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
                    bars.append(
                        Bar(
                            normalize_symbol(row["symbol"]),
                            t,
                            *(Decimal(row[c]) for c in ("open", "high", "low", "close")),
                        )
                    )
                except (ValueError, ArithmeticError) as exc:
                    raise ValueError(f"{path.name} ligne {line} : {exc}") from exc
        super().__init__(bars)


def price_feed_from_settings(settings) -> BarPriceFeed:
    if settings.market.source == "csv":
        return CsvPriceFeed(settings.market.csv_file)
    return SyntheticPriceFeed.from_settings(settings)


def _symbol_seed(seed: int, symbol: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}:{symbol}".encode()).digest()[:8], "big")


def _q(x: float) -> Decimal:
    return max(Decimal(repr(x)).quantize(CENT), CENT)
