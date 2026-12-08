"""Exécution par ordres limites du protocole v5 (docs/phase3_preregistration_v5.md, section 2).

Mêmes signaux et mêmes parts que le moteur v4 (``intraday.py``, inchangé) ; seule l'exécution change :
- entrée : achat limite au prix de clôture, valable une bougie, exécuté si le plus bas passe
  STRICTEMENT sous ce prix ; sinon annulé ;
- sortie : vente limite au prix de clôture, exécutée si le plus haut passe strictement au-dessus ;
  sinon vente au marché à l'ouverture suivante (une sortie n'est jamais abandonnée).
Comptabilité en ``Decimal``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from copybot.backtest.intraday import DAY, LEADER, TF, Bars, Intraday, IntradayResult, _floor, regime_by_bar
from copybot.backtest.models import Candle


def run_intraday_limit(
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
        pending: tuple[str, Decimal] | None = None  # ("buy", limite) | ("sell", limite) | ("market", 0)
        last_close = None
        k = 0
        values = [Decimal(0)] * (n_days + 1)

        def record(t, side, q, price, f, sym=sym):
            if on_order:
                on_order({"time": t, "symbol": sym, "side": side, "qty": q, "price": price, "fee": f})

        for i, x in enumerate(cs):
            while k <= n_days and day_marks[k] <= x.ts:
                values[k] = cash + (qty * last_close if qty and last_close is not None else Decimal(0))
                k += 1
            if x.ts < start:
                last_close = x.close
                if x.ts + tf == start and x.ts + tf >= go and sig.enter[i]:
                    pending = ("buy", x.close)
                continue
            nxt: tuple[str, Decimal] | None = None
            if pending is not None:
                kind, limit = pending
                if kind == "buy":
                    if x.low < limit:
                        q = _floor(cash / (limit * (1 + fee)), quantity_step)
                        if q > 0 and q * limit >= min_notional:
                            f = q * limit * fee
                            cash -= q * limit + f
                            qty, held, orders, fees = q, 0, orders + 1, fees + f
                            record(x.ts, "buy", q, limit, f)
                elif kind == "sell":
                    if x.high > limit:
                        f = qty * limit * fee
                        cash += qty * limit - f
                        record(x.ts, "sell", qty, limit, f)
                        qty, orders, fees = Decimal(0), orders + 1, fees + f
                    else:
                        nxt = ("market", Decimal(0))  # vente au marché à l'ouverture suivante
                else:  # vente au marché de secours, à l'ouverture de cette bougie
                    price = x.open * (1 - slip)
                    f = qty * price * fee
                    cash += qty * price - f
                    record(x.ts, "sell", qty, price, f)
                    qty, orders, fees = Decimal(0), orders + 1, fees + f
            pending = nxt
            last_close = x.close
            last_bar = x.ts + tf >= end
            if qty:
                held += 1
            if pending is not None or last_bar:
                continue
            if qty:
                force = (sig.max_hold is not None and held >= sig.max_hold) or (sig.flat_at_day_end and b.day_end[i])
                if sig.exit[i] or force:
                    pending = ("sell", x.close)
            elif x.ts + tf >= go and sig.enter[i]:
                pending = ("buy", x.close)
        while k <= n_days:
            values[k] = cash + (qty * last_close if qty and last_close is not None else Decimal(0))
            k += 1
        totals = [a + v for a, v in zip(totals, values)]
    totals[0] = initial_capital
    return IntradayResult(strategy.key(), day_marks, totals, orders, fees)
