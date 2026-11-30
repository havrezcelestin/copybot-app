"""Métriques de performance d'un backtest.

Les montants restent en ``Decimal`` ; les statistiques de rendement (volatilité, Sharpe,
Sortino) sont calculées en flottants sur les rendements par bougie, puis annualisées
avec le nombre de bougies par an d'un marché ouvert 24 h/24, 7 j/7 (crypto).
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from decimal import Decimal
from typing import Any

from copybot.backtest.engine import BacktestResult
from copybot.backtest.models import HUNDRED
from copybot.data.timeframes import tf_seconds

YEAR_SECONDS = 365.25 * 86400


def _q(x: Decimal, places: str = "0.01") -> str:
    return str(x.quantize(Decimal(places)))


def compute_metrics(r: BacktestResult) -> dict[str, Any]:
    eq = [p.equity for p in r.equity_curve]
    initial, final = r.initial_capital, eq[-1]
    rets = [float(b / a - 1) for a, b in zip(eq, eq[1:]) if a > 0]
    ppy = YEAR_SECONDS / tf_seconds(r.timeframe)
    years = (r.end - r.start).total_seconds() / YEAR_SECONDS

    vol = statistics.pstdev(rets) * math.sqrt(ppy) if len(rets) > 1 else 0.0
    mean = statistics.fmean(rets) if rets else 0.0
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0.0
    downside = math.sqrt(statistics.fmean([min(x, 0.0) ** 2 for x in rets])) if rets else 0.0
    total_return = (final / initial - 1) * HUNDRED
    cagr = ((float(final / initial)) ** (1 / years) - 1) * 100 if years > 0 and final > 0 else None

    trades = r.trades
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_win = sum((t.pnl for t in wins), Decimal(0))
    gross_loss = -sum((t.pnl for t in losses), Decimal(0))
    # Exposition : bougies passées en position (trades clôturés + position encore ouverte) / bougies.
    held = sum(t.bars_held for t in trades) + (r.open_position.bars_held if r.open_position else 0)
    exposure = held / r.candles
    market = (r.last_close / r.reference_open - 1) * HUNDRED  # marché brut, sans frais ni slippage

    return {
        "strategy": r.strategy.get("name"),
        "timeframe": r.timeframe,
        "candles": r.candles,
        "start_utc": r.start.isoformat(),
        "end_utc": r.end.isoformat(),
        "years": round(years, 3),
        "initial_capital": str(initial),
        "final_equity": _q(final),
        "total_return_pct": _q(total_return),
        "cagr_pct": round(cagr, 2) if cagr is not None else None,
        "max_drawdown_pct": _q(max(p.drawdown_pct for p in r.equity_curve)),
        "volatility_annual_pct": round(vol * 100, 2),
        "sharpe": round(mean / sd * math.sqrt(ppy), 3) if sd > 0 else None,
        "sortino": round(mean / downside * math.sqrt(ppy), 3) if downside > 0 else None,
        "market_gross_return_pct": _q(market),
        "trades": len(trades),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 2) if trades else None,
        "profit_factor": round(float(gross_win / gross_loss), 3) if gross_loss > 0 else None,
        "avg_trade_return_pct": _q(sum((t.return_pct for t in trades), Decimal(0)) / len(trades)) if trades else None,
        "best_trade_pct": _q(max(t.return_pct for t in trades)) if trades else None,
        "worst_trade_pct": _q(min(t.return_pct for t in trades)) if trades else None,
        "avg_bars_held": round(statistics.fmean(t.bars_held for t in trades), 1) if trades else None,
        "exposure_pct": round(exposure * 100, 2),
        "total_fees": _q(sum((t.fees for t in trades), Decimal(0)), "0.00000001"),
        "exits_by_reason": dict(sorted(Counter(t.exit_reason for t in trades).items())),
        "rejections": len(r.rejections),
        "rejections_by_reason": dict(sorted(Counter(x.reason for x in r.rejections).items())),
        "open_position_at_end": r.open_position is not None,
    }
