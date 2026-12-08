"""Moteur d'allocation du protocole v3 (section 2) et familles de stratégies déclarées. AUCUN appel réseau.

Chaque jour, à la clôture, une stratégie fixe un poids cible par paire (0 à 1, total ≤ 1) à partir des
SEULES bougies déjà closes. Le moteur exécute à l'ouverture suivante, avec frais, slippage et arrondis
prudents en ``Decimal`` (mêmes formules que le moteur v1), ventes avant achats, achats réduits au cash.

Règles (section 2) : seuil de rééquilibrage 2 points, paire utilisable à partir de sa 201e bougie,
poids maximal 50 % par paire si au moins 2 paires sont utilisables (100 % sinon).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from copybot.backtest.engine import BPS, Q8
from copybot.backtest.models import HUNDRED, Candle

ZERO, ONE = Decimal(0), Decimal(1)
V3_THRESHOLD = Decimal("0.02")
V3_MIN_HISTORY = 200  # une paire est utilisable à partir de sa 201e bougie
V3_MAX_PAIR_WEIGHT = Decimal("0.5")


# --------------------------------------------------------------------------- #
# Données vues par une stratégie
# --------------------------------------------------------------------------- #


class Series:
    """Clôtures d'une paire avec sommes cumulées : moyenne et rendement en O(1), jamais au-delà de ``i``."""

    def __init__(self, candles: list[Candle]) -> None:
        self.closes = [c.close for c in candles]
        self.prefix = [ZERO]
        for x in self.closes:
            self.prefix.append(self.prefix[-1] + x)
        logs = [0.0] + [math.log(b / a) for a, b in zip(self.closes, self.closes[1:])]
        self.lp = [0.0]
        self.lp2 = [0.0]
        for x in logs:
            self.lp.append(self.lp[-1] + x)
            self.lp2.append(self.lp2[-1] + x * x)

    def sma(self, i: int, n: int) -> Decimal | None:
        return (self.prefix[i + 1] - self.prefix[i + 1 - n]) / n if i + 1 >= n else None

    def ret(self, i: int, n: int) -> Decimal | None:
        return self.closes[i] / self.closes[i - n] - ONE if i >= n else None

    def vol(self, i: int, n: int) -> float | None:
        """Volatilité annualisée des n derniers rendements logarithmiques (jusqu'à la bougie i incluse)."""
        if i < n:
            return None
        s, s2 = self.lp[i + 1] - self.lp[i + 1 - n], self.lp2[i + 1] - self.lp2[i + 1 - n]
        var = max(s2 / n - (s / n) ** 2, 0.0)
        return math.sqrt(var * 365.25)


@dataclass(frozen=True)
class View:
    """Ce qu'une stratégie voit à la clôture d'une date : l'indice de la dernière bougie close par paire."""

    time: datetime
    index: dict[str, int]  # paires utilisables seulement
    series: dict[str, Series]


# --------------------------------------------------------------------------- #
# Familles déclarées (section 2)
# --------------------------------------------------------------------------- #


class Allocation:
    family = "?"

    def params(self) -> dict[str, str]:
        return {}

    def key(self) -> str:
        p = self.params()
        return self.family + ("(" + ", ".join(f"{k}={v}" for k, v in p.items()) + ")" if p else "")

    def weights(self, v: View) -> dict[str, Decimal]:  # pragma: no cover - interface
        raise NotImplementedError


def _equal(selected: list[str], universe: int) -> dict[str, Decimal]:
    return {s: ONE / universe for s in selected} if universe else {}


class ConstantExposure(Allocation):
    family = "constant"

    def __init__(self, w: str) -> None:
        self.w = Decimal(w)

    def params(self):
        return {"w": str(self.w)}

    def weights(self, v):
        return {s: self.w / len(v.index) for s in v.index}


class TrendPerPair(Allocation):
    family = "trend_pair"

    def __init__(self, n: int) -> None:
        self.n = int(n)

    def params(self):
        return {"n": str(self.n)}

    def weights(self, v):
        sel = [
            s for s, i in v.index.items() if (m := v.series[s].sma(i, self.n)) is not None and v.series[s].closes[i] > m
        ]
        return _equal(sel, len(v.index))


class BtcFilter(Allocation):
    family = "btc_filter"
    LEADER = "BTC/USDT"

    def __init__(self, n: int) -> None:
        self.n = int(n)

    def params(self):
        return {"n": str(self.n)}

    def risk_on(self, v) -> bool:
        i = v.index.get(self.LEADER)
        if i is None:
            return False
        m = v.series[self.LEADER].sma(i, self.n)
        return m is not None and v.series[self.LEADER].closes[i] > m

    def weights(self, v):
        return _equal(list(v.index), len(v.index)) if self.risk_on(v) else {}


class AbsMomentum(Allocation):
    family = "abs_momentum"

    def __init__(self, lookback: int) -> None:
        self.lookback = int(lookback)

    def params(self):
        return {"lookback": str(self.lookback)}

    def weights(self, v):
        sel = [s for s, i in v.index.items() if (r := v.series[s].ret(i, self.lookback)) is not None and r > 0]
        return _equal(sel, len(v.index))


class RelMomentum(Allocation):
    family = "rel_momentum"

    def __init__(self, lookback: int, k: int) -> None:
        self.lookback, self.k = int(lookback), int(k)

    def params(self):
        return {"lookback": str(self.lookback), "k": str(self.k)}

    def weights(self, v):
        rets = [(r, s) for s, i in v.index.items() if (r := v.series[s].ret(i, self.lookback)) is not None and r > 0]
        rets.sort(key=lambda x: (-x[0], x[1]))  # à égalité, ordre alphabétique (déterministe)
        top = [s for _, s in rets[: self.k]]
        return {s: ONE / max(self.k, 1) for s in top}


class VolTarget(Allocation):
    """Applique un ciblage de volatilité par paire : poids × min(1, cible / volatilité réalisée sur 30 jours)."""

    family = "vol_target"
    WINDOW = 30

    def __init__(self, base: Allocation, target: str) -> None:
        self.base, self.target = base, Decimal(target)

    def params(self):
        return {"base": self.base.key(), "target": str(self.target)}

    def weights(self, v):
        out = {}
        for s, w in self.base.weights(v).items():
            vol = v.series[s].vol(v.index[s], self.WINDOW)
            if vol is None or vol <= 0:
                continue
            out[s] = w * min(ONE, self.target / Decimal(repr(vol)))
        return out


class BtcAndTrend(Allocation):
    """Combinaison : filtre global BTC ET filtre de tendance par paire."""

    family = "btc_and_trend"

    def __init__(self, n_btc: int, n: int) -> None:
        self.btc, self.trend = BtcFilter(n_btc), TrendPerPair(n)

    def params(self):
        return {"n_btc": str(self.btc.n), "n": str(self.trend.n)}

    def weights(self, v):
        return self.trend.weights(v) if self.btc.risk_on(v) else {}


# --------------------------------------------------------------------------- #
# Moteur
# --------------------------------------------------------------------------- #


@dataclass
class AllocationResult:
    key: str
    times: list[datetime]
    values: list[Decimal]  # capital de départ, puis valeur à chaque clôture
    orders: int
    fees: Decimal
    holdings: dict[str, Decimal] = field(default_factory=dict)
    cash: Decimal = ZERO

    @property
    def final_equity(self) -> Decimal:
        return self.values[-1]


def cap_weights(raw: dict[str, Decimal], usable: int) -> dict[str, Decimal]:
    """Bornes de la section 2 : 0 ≤ poids ≤ 50 % (100 % s'il n'y a qu'une paire), total ≤ 1."""
    cap = V3_MAX_PAIR_WEIGHT if usable >= 2 else ONE
    w = {s: min(max(x, ZERO), cap) for s, x in raw.items() if x > 0}
    total = sum(w.values(), ZERO)
    if total > ONE:
        w = {s: x / total for s, x in w.items()}
    return w


def run_allocation(
    candles: dict[str, list[Candle]],
    strategy: Allocation,
    *,
    start: datetime,
    end: datetime,
    initial_capital: Decimal,
    fee_pct: Decimal,
    slippage_bps: Decimal,
    quantity_step: Decimal = Decimal("0.000001"),
    min_notional: Decimal = Decimal(5),
    threshold: Decimal = V3_THRESHOLD,
    on_order: Callable[[dict], None] | None = None,
) -> AllocationResult:
    """Allocation sur [start, end[ ; l'historique avant ``start`` sert aux décisions, rien après ``end``.

    ``on_order`` (facultatif) reçoit chaque ordre exécuté ; il ne change aucun calcul.
    """
    data = {s: [c for c in cs if c.ts < end] for s, cs in candles.items()}
    series = {s: Series(cs) for s, cs in data.items()}
    pos = {s: {c.ts: i for i, c in enumerate(cs)} for s, cs in data.items()}
    timeline = sorted({c.ts for cs in data.values() for c in cs if c.ts >= start})
    if len(timeline) < 2:
        raise ValueError("au moins 2 dates sont nécessaires")
    fee_rate, slip = fee_pct / HUNDRED, slippage_bps / BPS

    def floor_qty(q: Decimal) -> Decimal:
        return (q / quantity_step).to_integral_value(rounding=ROUND_FLOOR) * quantity_step

    def fee(notional: Decimal) -> Decimal:
        return (notional * fee_rate).quantize(Q8, rounding=ROUND_CEILING)

    last_index: dict[str, int] = {}  # dernière bougie close connue par paire

    def decide(t: datetime) -> dict[str, Decimal]:
        usable = {s: i for s, i in last_index.items() if i >= V3_MIN_HISTORY}
        if not usable:
            return {}
        return cap_weights(strategy.weights(View(t, usable, series)), len(usable))

    # Décision à la dernière clôture avant le début (si l'historique existe).
    for s, cs in data.items():
        before = [i for i, c in enumerate(cs) if c.ts < start]
        if before:
            last_index[s] = before[-1]
    target = decide(start) if last_index else {}

    cash, fees, orders = initial_capital, ZERO, 0
    qty = {s: ZERO for s in data}
    values, times = [initial_capital], [timeline[0]]
    for ti, t in enumerate(timeline):
        today = {s: data[s][pos[s][t]] for s in data if t in pos[s]}
        # 1. Exécution à l'ouverture des poids décidés à la clôture précédente.
        if today:
            equity = cash + sum(
                (q * (today[s].open if s in today else data[s][last_index[s]].close) for s, q in qty.items() if q > 0),
                ZERO,
            )
            plan = {}
            for s in today:
                cur = qty[s] * today[s].open / equity if equity > 0 else ZERO
                goal = target.get(s, ZERO)
                if goal == 0 and qty[s] > 0 or abs(goal - cur) > threshold:
                    plan[s] = goal
            for s in sorted(plan):  # ventes
                keep = floor_qty(plan[s] * equity / today[s].open)
                sell = qty[s] - keep
                if sell <= 0:
                    continue
                price = (today[s].open * (1 - slip)).quantize(Q8, rounding=ROUND_FLOOR)
                notional = (sell * price).quantize(Q8, rounding=ROUND_FLOOR)
                if notional < min_notional and keep > 0:
                    continue
                f = fee(notional)
                cash += notional - f
                fees += f
                qty[s] -= sell
                orders += 1
                if on_order:
                    on_order({"time": t, "symbol": s, "side": "sell", "qty": sell, "price": price, "fee": f})
            for s in sorted(plan):  # achats
                price = (today[s].open * (1 + slip)).quantize(Q8, rounding=ROUND_CEILING)
                buy = floor_qty((plan[s] * equity - qty[s] * today[s].open) / price)
                if buy <= 0:
                    continue
                buy = min(buy, floor_qty(cash / (price * (1 + fee_rate))))
                notional = (buy * price).quantize(Q8, rounding=ROUND_CEILING)
                f = fee(notional)
                while buy > 0 and notional + f > cash:
                    buy -= quantity_step
                    notional = (buy * price).quantize(Q8, rounding=ROUND_CEILING)
                    f = fee(notional)
                if buy <= 0 or notional < min_notional:
                    continue
                cash -= notional + f
                fees += f
                qty[s] += buy
                orders += 1
                if on_order:
                    on_order({"time": t, "symbol": s, "side": "buy", "qty": buy, "price": price, "fee": f})
        # 2. Valorisation à la clôture.
        for s in today:
            last_index[s] = pos[s][t]
        values.append(cash + sum((q * data[s][last_index[s]].close for s, q in qty.items() if q > 0), ZERO))
        times.append(t)
        # 3. Décision à la clôture (pas à la dernière date).
        if ti < len(timeline) - 1:
            target = decide(t)
    return AllocationResult(strategy.key(), times, values, orders, fees, {s: q for s, q in qty.items() if q > 0}, cash)


# --------------------------------------------------------------------------- #
# Grille d'exploration v3 (chaque configuration lancée est inscrite au registre)
# --------------------------------------------------------------------------- #


def v3_candidates() -> list[Allocation]:
    out: list[Allocation] = [ConstantExposure(w) for w in ("0.25", "0.5", "0.75", "1")]
    out += [TrendPerPair(n) for n in (20, 30, 50, 75, 100, 150, 200)]
    out += [BtcFilter(n) for n in (20, 30, 50, 75, 100, 150, 200)]
    out += [AbsMomentum(L) for L in (14, 30, 60, 90, 120, 180)]
    out += [RelMomentum(L, k) for L in (14, 30, 60, 90, 120, 180) for k in (1, 2)]
    out += [VolTarget(TrendPerPair(n), t) for n in (50, 100, 200) for t in ("0.3", "0.6")]
    out += [VolTarget(AbsMomentum(L), t) for L in (30, 90) for t in ("0.3", "0.6")]
    out += [VolTarget(BtcFilter(n), t) for n in (50, 100, 200) for t in ("0.3", "0.6")]
    out += [BtcAndTrend(nb, n) for nb in (100, 200) for n in (20, 50, 100)]
    return out
