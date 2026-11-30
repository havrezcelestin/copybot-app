"""Exports d'une simulation dans son dossier :

- ``summary.json``      : métriques + configuration complète (JSON, UTF-8)
- ``orders.csv``        : un ordre par ligne, avec son statut et son exécution
- ``fills.csv``         : toutes les exécutions (y compris stop-loss)
- ``rejections.csv``    : tous les refus, avec l'étape, la raison et le texte d'origine
- ``equity_curve.csv``  : courbe du capital (une ligne par instant simulé)
- ``positions.csv``     : positions en fin de simulation
- ``journal.jsonl``     : écrit au fil de l'eau par le journal

Les CSV sont en UTF-8 avec BOM (« utf-8-sig ») : Excel sous Windows affiche
ainsi correctement les accents. Les montants sont écrits en texte exact
(point décimal), sans arrondi flottant.
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.tracking.metrics import compute_metrics

CSV_ENCODING = "utf-8-sig"
Q4 = Decimal("0.0001")


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> Path:
    with path.open("w", encoding=CSV_ENCODING, newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for row in rows:
            w.writerow(["" if v is None else (v.isoformat() if hasattr(v, "isoformat") else str(v)) for v in row])
    return path


def export_run(result, out_dir: str | Path) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    broker = result.broker
    signals = result.signals_by_id
    intents = result.intents
    fills_by_order = {f.order_id: f for f in broker.fills}
    rejected_orders = {r.rejection.subject_id: r.rejection for r in result.rejections if r.stage == "broker"}
    pending = {o.id for o in broker.pending_orders}
    files: dict[str, Path] = {}

    # --- summary.json ------------------------------------------------------
    summary = compute_metrics(result)
    summary["settings"] = result.settings.model_dump(mode="json")
    files["summary"] = out / "summary.json"
    files["summary"].write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- orders.csv --------------------------------------------------------
    rows = []
    for o in result.orders.values():
        it = intents.get(o.intent_id)
        sig = signals.get(it.signal_id) if it else None
        f = fills_by_order.get(o.id)
        status = "FILLED" if f else ("PENDING" if o.id in pending else "REJECTED")
        rej = rejected_orders.get(o.id)
        rows.append(
            [
                o.id,
                o.intent_id,
                it.signal_id if it else None,
                sig.source if sig else None,
                sig.kind.value if sig else None,
                o.symbol,
                o.action.value,
                o.quantity,
                o.reference_price,
                o.stop_loss,
                o.requested_at,
                o.execute_at,
                status,
                f.price if f else None,
                f.fees if f else None,
                f.filled_at if f else None,
                f.cost_vs_reference_bps.quantize(Decimal(1)) if f else None,
                rej.reason.value if rej else None,
            ]
        )
    files["orders"] = _write_csv(
        out / "orders.csv",
        [
            "order_id",
            "intent_id",
            "signal_id",
            "source",
            "source_kind",
            "symbol",
            "action",
            "quantity",
            "reference_price",
            "stop_loss",
            "requested_at",
            "execute_at",
            "status",
            "fill_price",
            "fees",
            "filled_at",
            "cost_vs_reference_bps",
            "reject_reason",
        ],
        rows,
    )

    # --- fills.csv ---------------------------------------------------------
    rows = [
        [
            f.id,
            f.order_id,
            "SIGNAL" if f.order_id in result.orders else "STOP_LOSS",
            f.symbol,
            f.action.value,
            f.quantity,
            f.price,
            f.reference_price,
            f.fees,
            f.notional.quantize(Q4),
            f.cash_delta.quantize(Q4),
            f.filled_at,
        ]
        for f in broker.fills
    ]
    files["fills"] = _write_csv(
        out / "fills.csv",
        [
            "fill_id",
            "order_id",
            "origin",
            "symbol",
            "action",
            "quantity",
            "price",
            "reference_price",
            "fees",
            "notional",
            "cash_delta",
            "filled_at",
        ],
        rows,
    )

    # --- rejections.csv ----------------------------------------------------
    rows = []
    for staged in result.rejections:
        r = staged.rejection
        sig = signals.get(r.subject_id)
        if sig is None and r.subject_id in intents:
            sig = signals.get(intents[r.subject_id].signal_id)
        if sig is None and r.subject_id in result.orders:
            it = intents.get(result.orders[r.subject_id].intent_id)
            sig = signals.get(it.signal_id) if it else None
        raw = None
        if sig is not None:
            raw = sig.payload if isinstance(sig.payload, str) else json.dumps(sig.payload, ensure_ascii=False)
        rows.append(
            [r.id, staged.stage, r.reason.value, r.message, r.at, r.subject_id, sig.source if sig else None, raw]
        )
    files["rejections"] = _write_csv(
        out / "rejections.csv",
        [
            "rejection_id",
            "stage",
            "reason",
            "message",
            "at",
            "subject_id",
            "source",
            "raw_signal",
        ],
        rows,
    )

    # --- equity_curve.csv --------------------------------------------------
    rows = [
        [
            p.time,
            p.cash.quantize(Q4),
            p.positions_value.quantize(Q4),
            p.equity.quantize(Q4),
            p.drawdown_pct.quantize(Q4),
        ]
        for p in broker.equity_curve
    ]
    files["equity_curve"] = _write_csv(
        out / "equity_curve.csv", ["time", "cash", "positions_value", "equity", "drawdown_pct"], rows
    )

    # --- positions.csv -----------------------------------------------------
    rows = []
    for sym, p in sorted(broker.positions.items()):
        price = broker.feed.price_at(sym, result.end)
        rows.append(
            [
                sym,
                p.quantity,
                p.avg_cost.quantize(Q4),
                price,
                p.stop_loss,
                p.realized_pnl.quantize(Q4),
                p.unrealized_pnl(price).quantize(Q4) if p.is_open and price else 0,
            ]
        )
    files["positions"] = _write_csv(
        out / "positions.csv",
        [
            "symbol",
            "quantity",
            "avg_cost",
            "last_price",
            "stop_loss",
            "realized_pnl",
            "unrealized_pnl",
        ],
        rows,
    )
    return files
