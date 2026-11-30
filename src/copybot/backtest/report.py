"""Chargement des bougies depuis la base, et exports d'un backtest.

Exports (dossier ``outputs/backtests/<nom>/``) :
- ``backtest_summary.json`` : métriques, réglages, stratégie, source des données ;
- ``trades.csv``, ``equity.csv``, ``rejections.csv`` (UTF-8 avec BOM pour Excel).
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from copybot.backtest.engine import BacktestResult
from copybot.backtest.metrics import compute_metrics
from copybot.backtest.models import Candle, to_decimal

CSV_ENCODING = "utf-8-sig"
Q4 = Decimal("0.0001")


def load_candles(
    store, exchange: str, symbol: str, timeframe: str, start: datetime | None = None, end: datetime | None = None
) -> list[Candle]:
    df = store.load(exchange, symbol, timeframe, start, end)
    return [
        Candle(
            row.ts_utc.to_pydatetime(),
            to_decimal(row.open),
            to_decimal(row.high),
            to_decimal(row.low),
            to_decimal(row.close),
            to_decimal(row.volume),
        )
        for row in df.itertuples(index=False)
    ]


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    with path.open("w", encoding=CSV_ENCODING, newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for row in rows:
            w.writerow(["" if v is None else (v.isoformat() if hasattr(v, "isoformat") else str(v)) for v in row])


def export_backtest(result: BacktestResult, out_dir: str | Path, source: dict[str, Any]) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    summary = {
        "metrics": compute_metrics(result),
        "strategy": result.strategy,
        "settings": result.settings,
        "source": source,
    }
    files = {"summary": out / "backtest_summary.json"}
    files["summary"].write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    files["trades"] = out / "trades.csv"
    _write_csv(
        files["trades"],
        [
            "entry_time",
            "entry_price",
            "quantity",
            "entry_fee",
            "exit_time",
            "exit_price",
            "exit_fee",
            "exit_reason",
            "stop_loss",
            "take_profit",
            "bars_held",
            "pnl",
            "return_pct",
            "tag",
        ],
        [
            [
                t.entry_time,
                t.entry_price,
                t.quantity,
                t.entry_fee,
                t.exit_time,
                t.exit_price,
                t.exit_fee,
                t.exit_reason,
                t.stop_loss,
                t.take_profit,
                t.bars_held,
                t.pnl,
                t.return_pct.quantize(Q4),
                t.tag,
            ]
            for t in result.trades
        ],
    )

    files["equity"] = out / "equity.csv"
    _write_csv(
        files["equity"],
        ["time_utc", "cash", "position_value", "equity", "drawdown_pct", "in_position"],
        [[p.time, p.cash, p.position_value, p.equity, p.drawdown_pct, int(p.in_position)] for p in result.equity_curve],
    )

    files["rejections"] = out / "rejections.csv"
    _write_csv(
        files["rejections"], ["time_utc", "reason", "detail"], [[x.time, x.reason, x.detail] for x in result.rejections]
    )
    return files
