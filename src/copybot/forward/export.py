"""Données de l'app téléphone : un seul fichier ``status.json`` (argent FICTIF, aucune clé, aucune donnée perso).

Contenu : solde et courbe (bot contre « acheter et garder »), positions du jour avec la raison
(BTC au-dessus ou en dessous de sa moyenne, volatilité), historique des ordres fictifs et santé du
suivi. Tout est recalculé à partir des bougies et vérifié contre le journal : rien n'est inventé.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest import allocation
from copybot.backtest.allocation import BtcFilter, Series, VolTarget, run_allocation
from copybot.backtest.models import Candle
from copybot.backtest.trials import RegistryError, TrialRegistry
from copybot.forward import carnet as cn
from copybot.forward import tracker as tr

UTC = timezone.utc
DAY = timedelta(days=1)
Q2, Q8 = Decimal("0.01"), Decimal("0.00000001")
SIDES = {"buy": "achat", "sell": "vente"}


def _f(x: Decimal | None, q: Decimal = Q2) -> float | None:
    return None if x is None else float(x.quantize(q))


def signal(cfg: tr.ForwardConfig, candles: dict[str, list[Candle]]) -> dict[str, Any]:
    """Ce que le bot ferait à la prochaine ouverture, et pourquoi (dernière clôture connue de toutes les paires)."""
    strat = tr.strategy_from_key(cfg.strategy)
    common_end = min(cs[-1].ts for cs in candles.values()) + DAY
    data = {s: [c for c in cs if c.ts < common_end] for s, cs in candles.items()}
    series = {s: Series(cs) for s, cs in data.items()}
    index = {s: len(cs) - 1 for s, cs in data.items() if len(cs) > allocation.V3_MIN_HISTORY}
    weights = allocation.cap_weights(strat.weights(allocation.View(common_end - DAY, index, series)), len(index))
    out: dict[str, Any] = {
        "date": (common_end - DAY).date().isoformat(),
        "target_weights_pct": {s: _f(w * 100) for s, w in sorted(weights.items())},
        "invested_pct": _f(sum(weights.values(), Decimal(0)) * 100),
    }
    base = strat.base if isinstance(strat, VolTarget) else strat
    if isinstance(base, BtcFilter) and "BTC/USDT" in index:
        i = index["BTC/USDT"]
        close, sma = series["BTC/USDT"].closes[i], series["BTC/USDT"].sma(i, base.n)
        risk_on = sma is not None and close > sma
        out["btc"] = {"close": _f(close), "sma": _f(sma), "n": base.n, "above": risk_on}
        out["text"] = (
            f"Le BTC est au-dessus de sa moyenne des {base.n} derniers jours : le bot est investi."
            if risk_on
            else f"Le BTC est en dessous de sa moyenne des {base.n} derniers jours : le bot reste en cash, à l'abri."
        )
    if isinstance(strat, VolTarget):
        out["vol_target_pct"] = _f(strat.target * 100)
        out["vol30_pct"] = {
            s: round(v * 100, 1) for s in sorted(index) if (v := series[s].vol(index[s], strat.WINDOW)) is not None
        }
    return out


def build_status(
    paths: tr.Paths, candles: dict[str, list[Candle]], *, now: datetime, published_by: str = "copybot paper export"
) -> dict[str, Any]:
    return build_status_and_carnet(paths, candles, now=now, published_by=published_by)[0]


def build_status_and_carnet(
    paths: tr.Paths, candles: dict[str, list[Candle]], *, now: datetime, published_by: str = "copybot paper export"
) -> tuple[dict[str, Any], cn.Carnet]:
    """Comme ``build_status``, plus le carnet de bord du bot principal (mêmes ordres, même calcul)."""
    cfg = tr.load_config(paths)
    snap = tr.compute(cfg, candles, now=now)
    try:
        recorded = TrialRegistry(paths.journal).verify()
        journal = {"ok": True, "days": len(recorded), "detail": "chaîne d'empreintes intacte"}
    except RegistryError as exc:
        journal = {"ok": False, "days": 0, "detail": f"ALTÉRÉ : {exc}"}
    s = tr.summary(snap)
    status: dict[str, Any] = {
        "generated_utc": now.astimezone(UTC).isoformat(timespec="seconds"),
        "fictitious": True,
        "strategy": cfg.strategy,
        "start": cfg.start,
        "capital": float(Decimal(cfg.capital)),
        "currency": "USDT",
        "started": s["started"],
        "signal": signal(cfg, candles),
        "health": {
            "last_candles": snap.last_candle,
            "warnings": snap.warnings,
            "journal": journal,
            "published_by": published_by,
        },
    }
    if not s["started"]:
        status.update(
            {"summary": None, "curve": [], "positions": [], "cash": float(Decimal(cfg.capital)), "orders": []}
        )
        return status, main_carnet(cfg, snap, [], candles, now=now)
    orders: list[dict] = []
    end = datetime.fromisoformat(snap.days[-1]["date"]).replace(tzinfo=UTC) + DAY
    res = run_allocation(
        candles,
        tr.strategy_from_key(cfg.strategy),
        start=cfg.start_dt,
        end=end,
        initial_capital=Decimal(cfg.capital),
        fee_pct=Decimal(cfg.fee_pct),
        slippage_bps=Decimal(cfg.slippage_bps),
        quantity_step=Decimal(cfg.quantity_step),
        min_notional=Decimal(cfg.min_notional),
        on_order=orders.append,
    )
    if str(res.values[-1]) != snap.days[-1]["value"]:  # garde-fou : même calcul que le journal
        raise tr.ForwardError("l'export ne correspond pas au suivi : rien n'est publié")
    last_close = {s: [c for c in cs if c.ts < end][-1].close for s, cs in candles.items()}
    value = res.values[-1]
    positions = [
        {
            "symbol": sym,
            "qty": _f(q, Q8),
            "price": _f(last_close[sym]),
            "value": _f(q * last_close[sym]),
            "weight_pct": _f(q * last_close[sym] / value * 100),
        }
        for sym, q in sorted(res.holdings.items())
    ]
    status.update(
        {
            "summary": {
                "days": s["days"],
                "first": s["first"],
                "last": s["last"],
                "value": _f(s["value"]),
                "return_pct": _f(s["return_pct"]),
                "max_drawdown_pct": _f(s["max_drawdown_pct"]),
                "basket_value": _f(s["basket_value"]),
                "basket_return_pct": _f(s["basket_return_pct"]),
                "basket_max_drawdown_pct": _f(s["basket_max_drawdown_pct"]),
                "orders": snap.orders,
                "fees": _f(snap.fees),
            },
            "curve": [
                {"date": d["date"], "value": _f(Decimal(d["value"])), "basket": _f(Decimal(d["basket_value"]))}
                for d in snap.days
            ],
            "positions": positions,
            "cash": _f(res.cash),
            "orders": [
                {
                    "date": o["time"].date().isoformat(),
                    "symbol": o["symbol"],
                    "side": SIDES[o["side"]],
                    "qty": _f(o["qty"], Q8),
                    "price": _f(o["price"]),
                    "value": _f(o["qty"] * o["price"]),
                    "fee": _f(o["fee"], Q8),
                }
                for o in reversed(orders)  # le plus récent en premier
            ],
        }
    )
    return status, main_carnet(cfg, snap, orders, candles, now=now)


def main_carnet(cfg: tr.ForwardConfig, snap: tr.Snapshot, orders: list[dict], candles, *, now: datetime) -> cn.Carnet:
    """Carnet de bord du bot principal (panier du suivi, frais compris, comme référence)."""
    days = [(datetime.fromisoformat(d["date"]).date(), Decimal(d["value"])) for d in snap.days]
    basket = [Decimal(d["basket_value"]) for d in snap.days]
    return cn.build(
        capital=Decimal(cfg.capital),
        days=days,
        orders=orders,
        daily=candles,
        symbols=list(cfg.symbols),
        reason=cn.main_reason(candles),
        basket=basket,
        warnings=snap.warnings,
        today=now.date(),
    )


def challenger_carnet(
    snap, hourly: dict[str, list[Candle]], daily: dict[str, list[Candle]], *, now: datetime
) -> cn.Carnet:
    days = [(datetime.fromisoformat(d["date"]).date(), Decimal(d["value"])) for d in snap.days]
    return cn.build(
        capital=Decimal(snap.config.capital),
        days=days,
        orders=snap.orders,
        daily=daily,
        symbols=list(snap.config.symbols),
        reason=cn.challenger_reason(daily),
        fallback_cost=cn.market_fallback_cost(hourly),
        today=now.date(),
    )


def write_status(status: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "status.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)  # écriture atomique : l'app ne lit jamais un fichier à moitié écrit
    return path


def challenger_status(snap, daily: dict[str, list[Candle]]) -> dict[str, Any]:
    """Bloc « challenger » de status.json (essai horaire NON VALIDÉ)."""
    from copybot.forward import challenger as ch

    s = ch.summary(snap)
    cap = Decimal(snap.config.capital)
    out: dict[str, Any] = {
        "strategy": snap.config.strategy,
        "note": snap.config.note,
        "start": snap.config.start,
        "capital": float(cap),
        "started": s["started"],
        "last_bar": snap.last_bar,
    }
    if not s["started"]:
        return {**out, "summary": None, "curve": [], "positions": [], "cash": float(cap), "orders": []}
    last_day = snap.days[-1]["date"]
    price = {}
    for sym in snap.holdings:
        closes = [c for c in daily.get(sym, []) if c.ts.date().isoformat() <= last_day]
        price[sym] = closes[-1].close if closes else None
    return {
        **out,
        "summary": {
            "days": s["days"],
            "value": _f(s["value"]),
            "return_pct": _f(s["return_pct"]),
            "max_drawdown_pct": _f(s["max_drawdown_pct"]),
            "orders": s["orders"],
            "fees": _f(s["fees"]),
        },
        "curve": [{"date": d["date"], "value": _f(Decimal(d["value"]))} for d in snap.days],
        "positions": [
            {"symbol": sym, "qty": _f(q, Q8), "value": _f(q * price[sym]) if price[sym] else None}
            for sym, q in sorted(snap.holdings.items())
        ],
        "cash": _f(snap.cash),
        "orders": [
            {
                "date": o["time"].isoformat(timespec="minutes"),
                "symbol": o["symbol"],
                "side": SIDES[o["side"]],
                "qty": _f(o["qty"], Q8),
                "price": _f(o["price"]),
                "value": _f(o["qty"] * o["price"]),
                "fee": _f(o["fee"], Q8),
            }
            for o in reversed(snap.orders[-50:])
        ],
    }
