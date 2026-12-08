"""Moteur intraday du protocole v4 (docs/phase3_preregistration_v4.md, sections 2 et 3).

- Trois parts égales (une par paire), chacune entièrement investie ou en cash, sans levier ni vente
  à découvert.
- Signal à la clôture d'une bougie, avec les seules bougies closes ; exécution à l'ouverture suivante.
- Comptabilité en ``Decimal`` ; indicateurs en flottants pour la vitesse (vérifiés par les tests).
- Valeur relevée chaque jour à minuit UTC : statistiques journalières, comme en v2 et v3.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal

import numpy as np
import pandas as pd

from copybot.backtest.models import Candle

UTC = timezone.utc
DAY = timedelta(days=1)
TF = {"1h": timedelta(hours=1), "15m": timedelta(minutes=15)}
LEADER = "BTC/USDT"
REGIME_SMA = 50
TREND_BARS = 200  # rsi_revert : clôture au-dessus de sa moyenne des 200 bougies
RSI_MAX_HOLD = 24


# --------------------------------------------------------------------------- #
# Données préparées pour une paire
# --------------------------------------------------------------------------- #


@dataclass
class Bars:
    """Bougies intraday d'une paire : listes Decimal pour la comptabilité, tableaux float pour les signaux."""

    candles: list[Candle]
    tf: timedelta
    o: np.ndarray = field(init=False)
    h: np.ndarray = field(init=False)
    low: np.ndarray = field(init=False)
    c: np.ndarray = field(init=False)
    ts: list[datetime] = field(init=False)
    day_end: np.ndarray = field(init=False)
    hour_next: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        cs = self.candles
        self.ts = [x.ts for x in cs]
        self.o = np.array([float(x.open) for x in cs])
        self.h = np.array([float(x.high) for x in cs])
        self.low = np.array([float(x.low) for x in cs])
        self.c = np.array([float(x.close) for x in cs])
        days = np.array([t.date().toordinal() for t in self.ts])
        nxt = np.append(days[1:], days[-1] + 1) if len(cs) else days
        self.day_end = nxt != days  # la bougie suivante appartient à un autre jour UTC (ou il n'y en a pas)
        self.hour_next = np.array([(t + self.tf).hour for t in self.ts])


def regime_by_bar(bars: Bars, leader_daily: list[Candle]) -> np.ndarray:
    """Vrai si la dernière bougie journalière du BTC CLOSE à la clôture de la bougie i est au-dessus de sa SMA 50."""
    closes = np.array([float(x.close) for x in leader_daily])
    sma = pd.Series(closes).rolling(REGIME_SMA).mean().to_numpy()
    above = np.where(np.isnan(sma), False, closes > sma)
    close_times = np.array([(x.ts + DAY).timestamp() for x in leader_daily])
    bar_close = np.array([(t + bars.tf).timestamp() for t in bars.ts])
    idx = np.searchsorted(close_times, bar_close, side="right") - 1  # dernière journée close
    return np.where(idx >= 0, above[np.clip(idx, 0, None)], False)


def prev_day_range_and_open(bars: Bars, daily: list[Candle]) -> tuple[np.ndarray, np.ndarray]:
    """Pour chaque bougie : ouverture du jour UTC en cours et amplitude (haut - bas) de la veille close."""
    by_day = {x.ts.date(): x for x in daily}
    day_open = np.empty(len(bars.ts))
    rng = np.full(len(bars.ts), np.nan)
    cur, cur_open = None, np.nan
    for i, t in enumerate(bars.ts):
        d = t.date()
        if d != cur:
            cur, cur_open = d, bars.o[i]
            prev = by_day.get(d - timedelta(days=1))
            prev_rng = float(prev.high - prev.low) if prev else np.nan
        day_open[i] = cur_open
        rng[i] = prev_rng
    return day_open, rng


def rsi(close: np.ndarray, n: int) -> np.ndarray:
    d = np.diff(close, prepend=close[0])
    up = pd.Series(np.clip(d, 0, None)).ewm(alpha=1 / n, adjust=False).mean().to_numpy()
    dn = pd.Series(np.clip(-d, 0, None)).ewm(alpha=1 / n, adjust=False).mean().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(dn == 0, 100.0, 100 - 100 / (1 + up / dn))
    out[:n] = 50.0  # historique insuffisant : neutre
    return out


# --------------------------------------------------------------------------- #
# Stratégies
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Signals:
    enter: np.ndarray  # à la clôture de i : ouvrir (exécuté à l'ouverture de i+1)
    exit: np.ndarray  # à la clôture de i : fermer
    max_hold: int | None = None  # sortie forcée après ce nombre de bougies
    flat_at_day_end: bool = False  # sortie forcée à la dernière bougie du jour UTC


@dataclass(frozen=True)
class Intraday:
    family: str
    timeframe: str
    params_: tuple[tuple[str, object], ...]
    regime: bool

    def params(self) -> dict:
        return {**dict(self.params_), "tf": self.timeframe, "regime": self.regime}

    def key(self) -> str:
        inner = ", ".join(f"{k}={v}" for k, v in self.params_)
        sep = ", " if inner else ""
        return f"{self.family}({inner}{sep}tf={self.timeframe}, regime={'oui' if self.regime else 'non'})"

    def signals(self, bars: Bars, daily: list[Candle], regime: np.ndarray) -> Signals:
        p = dict(self.params_)
        n = len(bars.ts)
        if self.family == "always":
            sig = Signals(np.ones(n, bool), np.zeros(n, bool))
        elif self.family == "donchian":
            N = int(p["n"])
            hi = pd.Series(bars.h).rolling(N).max().shift(1).to_numpy()
            lo = pd.Series(bars.low).rolling(N // 2).min().shift(1).to_numpy()
            sig = Signals(np.nan_to_num(bars.c > hi), np.nan_to_num(bars.c < lo))
        elif self.family == "vol_breakout":
            day_open, rng = prev_day_range_and_open(bars, daily)
            k = float(p["k"])
            enter = np.where(np.isnan(rng), False, bars.c > day_open + k * rng) & ~bars.day_end
            sig = Signals(enter, np.zeros(n, bool), flat_at_day_end=True)
        elif self.family == "rsi_revert":
            r = rsi(bars.c, int(p["n"]))
            sma = pd.Series(bars.c).rolling(TREND_BARS).mean().to_numpy()
            trend = np.where(np.isnan(sma), False, bars.c > sma)
            sig = Signals((r < float(p["x"])) & trend, r > 50, max_hold=RSI_MAX_HOLD)
        elif self.family == "hours":
            a, b = int(p["a"]), int(p["b"])
            inside = (bars.hour_next >= a) & (bars.hour_next < b)
            sig = Signals(inside, ~inside)
        elif self.family == "ema_cross":
            f = pd.Series(bars.c).ewm(span=int(p["fast"]), adjust=False).mean().to_numpy()
            s = pd.Series(bars.c).ewm(span=int(p["slow"]), adjust=False).mean().to_numpy()
            warm = np.arange(n) >= int(p["slow"])
            sig = Signals((f > s) & warm, f <= s)
        else:
            raise ValueError(f"famille inconnue : {self.family}")
        if self.regime:
            return Signals(sig.enter & regime, sig.exit | ~regime, sig.max_hold, sig.flat_at_day_end)
        return sig


def v4_candidates() -> list[Intraday]:
    out: list[Intraday] = []
    for regime in (False, True):
        for tf, ns in (("1h", (24, 48, 96)), ("15m", (48, 96))):
            out += [Intraday("donchian", tf, (("n", n),), regime) for n in ns]
        for tf in ("1h", "15m"):
            out += [Intraday("vol_breakout", tf, (("k", k),), regime) for k in ("0.3", "0.5", "0.7")]
        out += [
            Intraday("rsi_revert", "1h", (("n", n), ("x", x)), regime) for n, x in ((2, 10), (2, 20), (4, 20), (4, 30))
        ]
        out += [Intraday("hours", "1h", (("a", a), ("b", b)), regime) for a, b in ((0, 8), (8, 16), (16, 24), (13, 21))]
        out += [
            Intraday("ema_cross", "1h", (("fast", f), ("slow", s)), regime) for f, s in ((12, 48), (24, 96), (48, 192))
        ]
    out.append(Intraday("always", "1h", (), False))
    return out


# --------------------------------------------------------------------------- #
# Simulation
# --------------------------------------------------------------------------- #


@dataclass
class IntradayResult:
    key: str
    days: list[datetime]  # minuit UTC de fin de chaque jour (days[0] = début)
    values: list[Decimal]  # values[0] = capital initial, values[k] = valeur à days[k]
    orders: int
    fees: Decimal


def _floor(q: Decimal, step: Decimal) -> Decimal:
    return (q / step).to_integral_value(rounding=ROUND_DOWN) * step


def run_intraday(
    bars: dict[str, list[Candle]],
    daily: dict[str, list[Candle]],
    strategy: Intraday,
    *,
    start: datetime,
    end: datetime,
    initial_capital: Decimal,
    fee_pct: Decimal,
    slippage_bps: Decimal,
    quantity_step: Decimal,
    min_notional: Decimal,
    usable_from: dict[str, datetime],
    on_order: Callable[[dict], None] | None = None,
) -> IntradayResult:
    """Simule la stratégie sur [start, end[ (bornes à minuit UTC). Les bougies antérieures servent d'historique."""
    fee = fee_pct / 100
    slip = slippage_bps / 10000
    symbols = sorted(bars)
    share = initial_capital / len(symbols)
    tf = TF[strategy.timeframe]
    n_days = (end - start) // DAY
    day_marks = [start + k * DAY for k in range(n_days + 1)]
    totals = [Decimal(0)] * (n_days + 1)
    orders, fees = 0, Decimal(0)
    leader = daily[LEADER]
    for sym in symbols:
        cs = [x for x in bars[sym] if x.ts + tf <= end]
        b = Bars(cs, tf)
        sig = strategy.signals(b, daily[sym], regime_by_bar(b, leader))
        go = max(start, usable_from.get(sym, end))
        cash, qty, held = share, Decimal(0), 0
        pending: str | None = None
        last_close = None
        k = 0  # prochain relevé journalier
        values = [Decimal(0)] * (n_days + 1)
        for i, x in enumerate(cs):
            # relevés journaliers dont la fin est atteinte avant l'ouverture de cette bougie
            while k <= n_days and day_marks[k] <= x.ts:
                values[k] = cash + (qty * last_close if qty and last_close is not None else Decimal(0))
                k += 1
            if x.ts < start:
                last_close = x.close
                # décision à la clôture qui tombe pile au début de la mesure : exécutée à sa 1re ouverture
                if x.ts + tf == start and x.ts + tf >= go and sig.enter[i]:
                    pending = "buy"
                continue
            # exécution de l'ordre décidé à la clôture précédente
            if pending == "buy":
                price = x.open * (1 + slip)
                q = _floor(cash / (price * (1 + fee)), quantity_step)
                if q > 0 and q * price >= min_notional:
                    f = q * price * fee
                    cash -= q * price + f
                    qty, held, orders, fees = q, 0, orders + 1, fees + f
                    if on_order:
                        on_order({"time": x.ts, "symbol": sym, "side": "buy", "qty": q, "price": price, "fee": f})
            elif pending == "sell":
                price = x.open * (1 - slip)
                f = qty * price * fee
                cash += qty * price - f
                if on_order:
                    on_order({"time": x.ts, "symbol": sym, "side": "sell", "qty": qty, "price": price, "fee": f})
                qty, orders, fees = Decimal(0), orders + 1, fees + f
            pending = None
            last_close = x.close
            last_bar = x.ts + tf >= end
            if qty:
                held += 1
                force = (sig.max_hold is not None and held >= sig.max_hold) or (sig.flat_at_day_end and b.day_end[i])
                if not last_bar and (sig.exit[i] or force):
                    pending = "sell"
            elif x.ts + tf >= go and not last_bar and sig.enter[i]:
                pending = "buy"
        while k <= n_days:
            values[k] = cash + (qty * last_close if qty and last_close is not None else Decimal(0))
            k += 1
        totals = [a + v for a, v in zip(totals, values)]
    totals[0] = initial_capital
    return IntradayResult(strategy.key(), day_marks, totals, orders, fees)
