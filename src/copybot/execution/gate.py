"""Contrôles avant ordre : approbation et limites de risque. Fonction pure, déterministe.

Règles générales :
- **Refus par défaut :** une donnée manquante, une valeur inconnue ou un contrôle non applicable
  conduit à refuser une ENTRÉE.
- **Les actions qui réduisent le risque** (sortie, relèvement de stop) sont toujours autorisées,
  même sans approbation et même si l'arrêt d'urgence est actif : on ne bloque jamais une protection.
- **dry_run :** tous les contrôles sont calculés et journalisés (« aurait été accepté / refusé »),
  mais RIEN n'est exécuté.
- **Seuls ``dry_run`` et ``paper`` existent.** Tout autre mode est refusé ici aussi (défense en profondeur).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from copybot.backtest.models import EnterLong, ExitLong, RaiseStop

HUNDRED = Decimal(100)
ALLOWED_MODES = ("dry_run", "paper")


@dataclass(frozen=True)
class GateCheck:
    name: str
    passed: bool
    value: str
    limit: str


@dataclass
class GateInput:
    mode: str
    trigger_kind: str  # "live" (bougie qui vient de se clôturer) ou "replay" (historique)
    action: Any
    close: Decimal  # clôture de la bougie de décision
    cash: Decimal
    equity: Decimal
    drawdown_pct: Decimal
    day_start_equity: Decimal
    orders_today: int
    approval: dict | None  # approbation active pour ce mode et ces paramètres, sinon None
    kill_switch_active: bool
    now: datetime
    candle_close: datetime
    latest_close: Decimal
    taker_fee_pct: Decimal
    limits: Any  # ExecConfig


@dataclass
class GateResult:
    outcome: str  # no_action, approved, refused, dry_run
    effective: bool  # l'action est-elle réellement appliquée ?
    checks: list[GateCheck] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    would_pass: bool = True


def action_kind(action: Any) -> str:
    if action is None:
        return "none"
    if isinstance(action, EnterLong):
        return "enter_long"
    if isinstance(action, ExitLong):
        return "exit_long"
    if isinstance(action, RaiseStop):
        return "raise_stop"
    return "unknown"


def _estimate_entry(g: GateInput) -> tuple[Decimal, Decimal | None]:
    """Montant engagé et perte au stop estimés au prix de décision (comme le moteur dimensionne)."""
    a: EnterLong = g.action
    unit = g.close * (1 + g.taker_fee_pct / HUNDRED)
    stop = a.stop_loss
    if a.stop_loss_pct is not None:
        stop = g.close * (1 - a.stop_loss_pct / HUNDRED)
    if a.fraction is not None:
        qty = g.cash * a.fraction / unit
    elif stop is not None and g.close > stop:
        qty = g.cash * a.risk_fraction / (g.close - stop)
    else:
        qty = Decimal(0)
    qty = min(qty, g.cash / unit)
    risk = qty * (g.close - stop) if stop is not None else None
    return qty * g.close, risk


def evaluate_gate(g: GateInput) -> GateResult:
    kind = action_kind(g.action)
    lim = g.limits
    checks: list[GateCheck] = []

    def check(name: str, passed: bool, value: Any, limit: Any) -> None:
        checks.append(GateCheck(name, bool(passed), str(value), str(limit)))

    check("mode", g.mode in ALLOWED_MODES, g.mode, "dry_run | paper (simulation uniquement)")
    if g.mode not in ALLOWED_MODES:
        return GateResult("refused", False, checks, ["MODE_NOT_ALLOWED"], False)
    if kind == "none":
        return GateResult("no_action", False, checks, [], True)
    if kind == "unknown":
        check("action", False, type(g.action).__name__, "EnterLong | ExitLong | RaiseStop")
        return GateResult("refused", False, checks, ["UNKNOWN_ACTION"], False)

    if kind in ("exit_long", "raise_stop"):
        check("réduction du risque", True, kind, "toujours autorisée")
    else:
        approved = g.approval is not None
        check(
            "approbation",
            approved,
            g.approval["id"] if approved else "aucune",
            f"approbation active pour le mode {g.mode} et ces paramètres exacts",
        )
        check("arrêt d'urgence", not g.kill_switch_active, "actif" if g.kill_switch_active else "inactif", "inactif")
        check(
            "drawdown", g.drawdown_pct < lim.max_drawdown_pct, f"{g.drawdown_pct:.2f} %", f"< {lim.max_drawdown_pct} %"
        )
        has_stop = g.action.stop_loss is not None or g.action.stop_loss_pct is not None
        check(
            "stop obligatoire",
            has_stop or not lim.require_stop_loss,
            "présent" if has_stop else "absent",
            "requis" if lim.require_stop_loss else "facultatif",
        )
        notional, risk = _estimate_entry(g)
        pos_pct = notional / g.equity * HUNDRED if g.equity > 0 else HUNDRED * 1000
        check("exposition", pos_pct <= lim.max_position_pct, f"{pos_pct:.2f} %", f"≤ {lim.max_position_pct} %")
        if risk is None:
            check(
                "risque au stop",
                not lim.require_stop_loss,
                "non calculable (pas de stop)",
                f"≤ {lim.max_risk_per_trade_pct} %",
            )
        else:
            risk_pct = risk / g.equity * HUNDRED if g.equity > 0 else HUNDRED * 1000
            check(
                "risque au stop",
                risk_pct <= lim.max_risk_per_trade_pct,
                f"{risk_pct:.2f} %",
                f"≤ {lim.max_risk_per_trade_pct} %",
            )
        check("ordres du jour", g.orders_today < lim.max_orders_per_day, g.orders_today, f"< {lim.max_orders_per_day}")
        day_loss = (g.day_start_equity - g.equity) / g.day_start_equity * HUNDRED if g.day_start_equity > 0 else 0
        check(
            "perte du jour",
            day_loss < lim.max_daily_loss_pct,
            f"{Decimal(day_loss):.2f} %",
            f"< {lim.max_daily_loss_pct} %",
        )
        check("levier / vente à découvert", notional <= g.cash or g.cash <= 0, "au comptant, achat seul", "interdits")
        if g.trigger_kind == "live":
            delay = (g.now - g.candle_close).total_seconds() / 60
            check(
                "délai de décision",
                delay <= lim.max_decision_delay_minutes,
                f"{delay:.0f} min",
                f"≤ {lim.max_decision_delay_minutes} min",
            )
            dev = abs(g.close - g.latest_close) / g.latest_close * HUNDRED if g.latest_close > 0 else HUNDRED
            check(
                "écart de prix",
                dev <= lim.max_price_deviation_pct,
                f"{dev:.2f} %",
                f"≤ {lim.max_price_deviation_pct} %",
            )
        else:
            check("rejeu historique", g.mode in ALLOWED_MODES, "rejeu", "seulement en simulation")

    failed = [c.name for c in checks if not c.passed]
    would_pass = not failed
    if g.mode == "dry_run":
        return GateResult("dry_run", False, checks, [f"REFUS: {n}" for n in failed], would_pass)
    if failed:
        return GateResult("refused", False, checks, failed, False)
    return GateResult("approved", True, checks, [], True)
