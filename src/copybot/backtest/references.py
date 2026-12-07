"""Références et régimes du protocole v2 (section 3, critères 2, 5 et 7, annexe A2). AUCUN appel réseau.

- ``basket_buy_and_hold`` : panier à parts égales des paires disponibles, rééquilibré à l'ouverture
  de la première bougie de chaque mois, avec les mêmes coûts que la stratégie (en ``Decimal``).
- ``vol_matched`` : panier × w + cash × (1 − w), w = volatilité stratégie / volatilité panier ≤ 1.
- ``classify_regime`` / ``regime_check`` : régimes baissier / neutre / haussier à ±20 % et règle
  du critère 7 sur les rendements composés de chaque régime.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, Decimal

from copybot.backtest.engine import BPS, Q8
from copybot.backtest.inference import daily_returns
from copybot.backtest.models import HUNDRED, Candle

ONE = Decimal(1)
V2_REGIME_THRESHOLD = Decimal("0.20")
V2_BEAR_MAX_LOSS_SHARE = Decimal("0.5")
V2_BULL_MIN_GAIN_SHARE = Decimal("0.3")
BEAR, NEUTRAL, BULL = "baissier", "neutre", "haussier"


@dataclass(frozen=True)
class CurvePoint:
    time: datetime
    equity: Decimal


@dataclass(frozen=True)
class BasketResult:
    curve: list[CurvePoint]
    rebalances: int
    fees: Decimal
    holdings: dict[str, Decimal]
    cash: Decimal

    @property
    def final_equity(self) -> Decimal:
        return self.curve[-1].equity

    @property
    def values(self) -> list[Decimal]:
        return [p.equity for p in self.curve]


def basket_buy_and_hold(
    candles: dict[str, list[Candle]],
    *,
    start: datetime,
    end: datetime,
    initial_capital: Decimal,
    taker_fee_pct: Decimal,
    slippage_bps: Decimal,
    quantity_step: Decimal = Q8,
    asset_starts: dict[str, datetime] | None = None,
) -> BasketResult:
    """B&H panier sur [start, end] (annexe A2, point 5). Le calendrier est l'union des dates des paires."""
    if initial_capital <= 0:
        raise ValueError("le capital initial doit être > 0")
    fee_rate, slip = taker_fee_pct / HUNDRED, slippage_bps / BPS
    starts = asset_starts or {}
    by_date = {s: {c.ts: c for c in cs if start <= c.ts <= end} for s, cs in candles.items()}
    timeline = sorted({t for d in by_date.values() for t in d})
    if not timeline:
        raise ValueError("aucune bougie dans la période")

    def floor_qty(q: Decimal) -> Decimal:
        return (q / quantity_step).to_integral_value(rounding=ROUND_FLOOR) * quantity_step

    def fee(notional: Decimal) -> Decimal:
        return (notional * fee_rate).quantize(Q8, rounding=ROUND_CEILING)

    cash, fees, rebalances = initial_capital, Decimal(0), 0
    qty: dict[str, Decimal] = {s: Decimal(0) for s in candles}
    last_close: dict[str, Decimal] = {}
    curve: list[CurvePoint] = []
    month = None

    for t in timeline:
        today = {s: d[t] for s, d in by_date.items() if t in d}
        if (t.year, t.month) != month:  # première bougie de la période ou du mois : rééquilibrage à l'ouverture
            month = (t.year, t.month)
            available = [s for s in sorted(today) if t >= starts.get(s, t)]
            if available:
                rebalances += 1
                opens = {s: c.open for s, c in today.items()}
                # Une paire détenue sans bougie aujourd'hui est valorisée à sa dernière clôture et n'est pas échangée.
                held_value = sum(
                    (q * (opens[s] if s in opens else last_close[s]) for s, q in qty.items() if q > 0), Decimal(0)
                )
                target = (cash + held_value) / len(available)
                tradable = set(today)
                # 1. Ventes : paires sorties du panier, puis excédents.
                for s in sorted(qty):
                    if qty[s] <= 0 or s not in tradable:
                        continue
                    keep = floor_qty(target / opens[s]) if s in available else Decimal(0)
                    sell = qty[s] - keep
                    if sell <= 0:
                        continue
                    price = (opens[s] * (1 - slip)).quantize(Q8, rounding=ROUND_FLOOR)
                    notional = (sell * price).quantize(Q8, rounding=ROUND_FLOOR)
                    f = fee(notional)
                    cash += notional - f
                    fees += f
                    qty[s] -= sell
                # 2. Achats, dans l'ordre de priorité, réduits si le cash ne suffit pas.
                for s in available:
                    price = (opens[s] * (1 + slip)).quantize(Q8, rounding=ROUND_CEILING)
                    buy = floor_qty((target - qty[s] * opens[s]) / price)
                    if buy <= 0:
                        continue
                    buy = min(buy, floor_qty(cash / (price * (1 + fee_rate))))
                    notional = (buy * price).quantize(Q8, rounding=ROUND_CEILING)
                    f = fee(notional)
                    while buy > 0 and notional + f > cash:  # frais arrondis au 1e-8 supérieur
                        buy -= quantity_step
                        notional = (buy * price).quantize(Q8, rounding=ROUND_CEILING)
                        f = fee(notional)
                    if buy <= 0:
                        continue
                    cash -= notional + f
                    fees += f
                    qty[s] += buy
        for s, c in today.items():
            last_close[s] = c.close
        value = cash + sum((q * last_close[s] for s, q in qty.items() if q > 0), Decimal(0))
        curve.append(CurvePoint(t, value))
    return BasketResult(curve, rebalances, fees, {s: q for s, q in qty.items() if q > 0}, cash)


def annual_volatility(values: Sequence[Decimal]) -> float:
    """Écart-type de population des rendements journaliers (l'annualisation s'annule dans le ratio)."""
    rets = daily_returns(values)
    return statistics.pstdev(rets) if len(rets) > 1 else 0.0


@dataclass(frozen=True)
class VolMatched:
    weight: Decimal
    values: list[Decimal]


def vol_matched(basket: Sequence[Decimal], strategy: Sequence[Decimal], start_capital: Decimal) -> VolMatched:
    """B&H panier à volatilité égale sur UNE période de test (annexe A2, point 6).

    ``basket`` et ``strategy`` : valeurs aux mêmes dates. w est arrondi à 1e-8 ; la part en cash ne
    rapporte rien et ne coûte rien.
    """
    if len(basket) != len(strategy):
        raise ValueError(f"séries de longueurs différentes : {len(basket)} ≠ {len(strategy)}")
    vb, vs = annual_volatility(basket), annual_volatility(strategy)
    w = Decimal(0) if vb == 0 else min(ONE, Decimal(repr(vs / vb))).quantize(Q8, rounding=ROUND_HALF_EVEN)
    b0 = basket[0]
    return VolMatched(w, [start_capital * (w * b / b0 + ONE - w) for b in basket])


def period_return(values: Sequence[Decimal]) -> Decimal:
    return values[-1] / values[0] - ONE


def classify_regime(basket_return: Decimal) -> str:
    """Baissier < −20 %, haussier > +20 %, neutre sinon (bornes comprises dans « neutre »)."""
    if basket_return < -V2_REGIME_THRESHOLD:
        return BEAR
    if basket_return > V2_REGIME_THRESHOLD:
        return BULL
    return NEUTRAL


@dataclass(frozen=True)
class RegimeSummary:
    regime: str
    periods: int
    strategy_return: Decimal  # composé sur les périodes du régime
    basket_return: Decimal
    passed: bool | None  # None pour le régime neutre (sans règle)


@dataclass(frozen=True)
class RegimeCheck:
    summaries: dict[str, RegimeSummary]
    passed: bool
    reason: str


def regime_check(periods: Sequence[tuple[Decimal, Decimal]]) -> RegimeCheck:
    """Critère 7. ``periods`` : (rendement stratégie, rendement panier) de chaque période de test."""
    groups: dict[str, list[tuple[Decimal, Decimal]]] = {BEAR: [], NEUTRAL: [], BULL: []}
    for rs, rb in periods:
        groups[classify_regime(rb)].append((rs, rb))

    def compound(xs):
        acc = ONE
        for x in xs:
            acc *= ONE + x
        return acc - ONE

    summaries = {}
    for regime, items in groups.items():
        rs, rb = compound(r for r, _ in items), compound(b for _, b in items)
        if not items or regime == NEUTRAL:
            ok = None
        elif regime == BEAR:
            ok = rs > V2_BEAR_MAX_LOSS_SHARE * rb
        else:
            ok = rs >= V2_BULL_MIN_GAIN_SHARE * rb
        summaries[regime] = RegimeSummary(regime, len(items), rs, rb, ok)

    missing = [r for r in (BEAR, BULL) if not groups[r]]
    if missing:
        return RegimeCheck(summaries, False, f"aucune période en régime {' ni '.join(missing)}")
    failed = [r for r in (BEAR, BULL) if not summaries[r].passed]
    if failed:
        return RegimeCheck(summaries, False, f"règle non remplie en régime {' et '.join(failed)}")
    return RegimeCheck(summaries, True, "règles remplies en régime baissier et haussier")
