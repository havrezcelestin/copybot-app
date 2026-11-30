"""Métriques de performance calculées à la fin d'une simulation.

Coût du retard (``delay_cost_bps_by_source``) : pour chaque exécution issue
d'un signal, écart entre le prix obtenu et le prix du marché au moment où le
trade d'origine a eu lieu (``event_at`` ; à défaut, l'heure de réception), en
points de base, positif = défavorable. Il additionne le retard de la source
(ex. déclaration publiée 45 jours après), la latence d'exécution et le slippage.

Identité vérifiée par les tests :
    capital final - capital initial = PnL réalisé + PnL latent
(les frais d'achat sont dans le coût moyen, les frais de vente dans le PnL réalisé).
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

from copybot.models import Action

HUNDRED = Decimal(100)
CENT = Decimal("0.01")


def _q(x: Decimal, step: Decimal = CENT) -> Decimal:
    return x.quantize(step)


def compute_metrics(result) -> dict[str, Any]:
    broker, s = result.broker, result.settings
    end = result.end
    initial = s.simulation.initial_capital
    final = broker.equity_at(end)

    realized = sum((p.realized_pnl for p in broker.positions.values()), Decimal(0))
    unrealized = sum(
        (
            p.unrealized_pnl(broker.feed.price_at(sym, end) or p.avg_cost)
            for sym, p in broker.positions.items()
            if p.is_open
        ),
        Decimal(0),
    )
    fees = sum((f.fees for f in broker.fills), Decimal(0))

    curve = broker.equity_curve
    max_dd = max((p.drawdown_pct for p in curve), default=Decimal(0))

    stop_fills = [f for f in broker.fills if f.order_id not in result.orders]
    signal_fills = [f for f in broker.fills if f.order_id in result.orders]
    costs = [f.cost_vs_reference_bps for f in signal_fills]

    # Ventes gagnantes : PnL réalisé de chaque vente (recalculé dans l'ordre).
    wins, losses = _sell_outcomes(broker.fills)

    by_reason = Counter(r.rejection.reason.value for r in result.rejections)
    by_stage = Counter(r.stage for r in result.rejections)
    by_source = Counter(sig.kind.value for sig in result.signals)
    pending = len(broker.pending_orders)
    delay = _delay_cost_by_source(result, signal_fills)

    return {
        "mode": s.simulation.mode,
        "seed": s.simulation.seed,
        "latency_seconds": s.execution.latency_seconds,
        "informed_signals": s.market.informed_signals,
        "start": result.start.isoformat(),
        "end": end.isoformat(),
        "currency": s.simulation.currency,
        "initial_capital": str(initial),
        "final_equity": str(_q(final)),
        "total_return_pct": str(_q((final - initial) / initial * HUNDRED)),
        "realized_pnl": str(_q(realized)),
        "unrealized_pnl": str(_q(unrealized)),
        "total_fees": str(_q(fees)),
        "final_cash": str(_q(broker.cash)),
        "max_drawdown_pct": str(_q(max_dd)),
        "kill_switch_at": broker.kill_switch_at.isoformat() if broker.kill_switch_at else None,
        "counts": {
            "signals": len(result.signals),
            "signals_by_source": dict(sorted(by_source.items())),
            "intents": len(result.intents),
            "orders": len(result.orders),
            "fills": len(broker.fills),
            "fills_from_signals": len(signal_fills),
            "stop_loss_fills": len(stop_fills),
            "pending_orders_at_end": pending,
            "rejections": len(result.rejections),
            "rejections_by_stage": dict(sorted(by_stage.items())),
            "rejections_by_reason": dict(sorted(by_reason.items())),
            "winning_sells": wins,
            "losing_sells": losses,
        },
        "win_rate_pct": str(_q(Decimal(wins) / Decimal(wins + losses) * HUNDRED)) if wins + losses else None,
        "avg_execution_cost_bps": str(_q(sum(costs, Decimal(0)) / len(costs))) if costs else None,
        "delay_cost_bps_by_source": delay,
        "open_positions": {
            sym: {"quantity": str(p.quantity), "avg_cost": str(_q(p.avg_cost, Decimal("0.0001")))}
            for sym, p in sorted(broker.positions.items())
            if p.is_open
        },
    }


def _sell_outcomes(fills) -> tuple[int, int]:
    from copybot.models import Position

    positions: dict[str, Position] = {}
    wins = losses = 0
    for f in fills:
        pos = positions.setdefault(f.symbol, Position(symbol=f.symbol))
        pnl = pos.apply_fill(f)
        if f.action is Action.SELL:
            if pnl > 0:
                wins += 1
            else:
                losses += 1
    return wins, losses


def _delay_cost_by_source(result, signal_fills) -> dict[str, str]:
    """Coût moyen du retard total (source + exécution) par type de source, en pb."""
    feed, signals = result.broker.feed, result.signals_by_id
    per_kind: dict[str, list[Decimal]] = {}
    for f in signal_fills:
        order = result.orders[f.order_id]
        sig = signals[result.intents[order.intent_id].signal_id]
        ref = feed.price_at(f.symbol, sig.event_at or sig.received_at)
        if ref is None:
            continue
        diff = (f.price - ref) / ref * 10_000
        per_kind.setdefault(sig.kind.value, []).append(diff if f.action is Action.BUY else -diff)
    return {k: str(_q(sum(v, Decimal(0)) / len(v))) for k, v in sorted(per_kind.items())}
