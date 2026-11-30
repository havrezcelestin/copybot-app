"""Chargement des dossiers d'exports produits par ``copybot run``.

Indépendant de Streamlit (donc testable seul) : le dashboard s'en sert pour
lister les simulations disponibles et lire leurs fichiers en DataFrames.

Un dossier de simulation valide contient au minimum ``summary.json`` et
``equity_curve.csv`` ; les autres fichiers sont facultatifs (DataFrame vide).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

REQUIRED = ("summary.json", "equity_curve.csv")
CSV_FILES = {
    "equity": ("equity_curve.csv", ["time"], ["cash", "positions_value", "equity", "drawdown_pct"]),
    "orders": (
        "orders.csv",
        ["requested_at", "execute_at", "filled_at"],
        ["quantity", "reference_price", "stop_loss", "fill_price", "fees", "cost_vs_reference_bps"],
    ),
    "fills": ("fills.csv", ["filled_at"], ["quantity", "price", "reference_price", "fees", "notional", "cash_delta"]),
    "rejections": ("rejections.csv", ["at"], []),
    "positions": (
        "positions.csv",
        [],
        ["quantity", "avg_cost", "last_price", "stop_loss", "realized_pnl", "unrealized_pnl"],
    ),
}


class RunLoadError(ValueError):
    """Dossier de simulation absent ou incomplet."""


@dataclass
class RunInfo:
    name: str
    path: Path
    summary: dict[str, Any]

    @property
    def label(self) -> str:
        s = self.summary
        return (
            f"{self.name} — graine {s.get('seed')}, latence {s.get('latency_seconds')} s, {s.get('total_return_pct')} %"
        )


@dataclass
class RunData:
    info: RunInfo
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    journal_lines: int = 0

    def __getattr__(self, name: str) -> pd.DataFrame:
        frames = self.__dict__.get("frames", {})
        if name in frames:
            return frames[name]
        raise AttributeError(name)

    @property
    def summary(self) -> dict[str, Any]:
        return self.info.summary


def is_run_dir(path: Path) -> bool:
    return path.is_dir() and all((path / f).is_file() for f in REQUIRED)


def read_summary(path: Path) -> dict[str, Any]:
    try:
        return json.loads((path / "summary.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RunLoadError(f"summary.json illisible dans {path} : {exc}") from exc


def _walk_dirs(base: Path, max_depth: int) -> list[Path]:
    found, frontier = [base], [base]
    for _ in range(max_depth):
        nxt = []
        for d in frontier:
            try:
                nxt.extend(sorted(p for p in d.iterdir() if p.is_dir()))
            except OSError:
                continue
        found.extend(nxt)
        frontier = nxt
    return found


def list_runs(base: str | Path, max_depth: int = 3) -> list[RunInfo]:
    """Simulations trouvées sous ``base`` (sous-dossiers de comparaison compris),
    les plus récentes d'abord. Le nom affiché est le chemin relatif à ``base``."""
    base = Path(base)
    if not base.exists():
        return []
    runs = []
    for p in _walk_dirs(base, max_depth):
        if not is_run_dir(p):
            continue
        try:
            name = p.name if p == base else p.relative_to(base).as_posix()
            runs.append(RunInfo(name, p, read_summary(p)))
        except RunLoadError:
            continue
    runs.sort(key=lambda r: (r.path.stat().st_mtime, r.name), reverse=True)
    return runs


# --------------------------------------------------------------------------- #
# Comparaisons de latence (copybot sweep-latency)
# --------------------------------------------------------------------------- #


@dataclass
class SweepData:
    name: str
    path: Path
    comparison: pd.DataFrame  # une ligne par scénario (et par graine si plusieurs)
    aggregate: pd.DataFrame  # vide si une seule graine

    @property
    def multi_seed(self) -> bool:
        return not self.aggregate.empty

    @property
    def seeds(self) -> int:
        return int(self.comparison["seed"].nunique()) if "seed" in self.comparison else 1


SWEEP_NUMBERS = [
    "latency_seconds",
    "final_equity",
    "total_return_pct",
    "realized_pnl",
    "unrealized_pnl",
    "total_fees",
    "max_drawdown_pct",
    "orders",
    "fills",
    "stop_loss_fills",
    "pending_orders_at_end",
    "rejections",
    "avg_execution_cost_bps",
    "delay_cost_bps_channel",
    "delay_cost_bps_disclosure",
    "delay_cost_bps_portfolio",
    "seed",
    "seeds",
    "fills_mean",
    "rejections_mean",
    "kill_switch_runs",
]


def list_sweeps(base: str | Path, max_depth: int = 2) -> list[Path]:
    base = Path(base)
    if not base.exists():
        return []
    sweeps = [p for p in _walk_dirs(base, max_depth) if (p / "comparison.csv").is_file()]
    return sorted(sweeps, key=lambda p: p.stat().st_mtime, reverse=True)


def _numeric_frame(path: Path) -> pd.DataFrame:
    if not path.is_file():
        return pd.DataFrame()
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    for col in df.columns:
        if col in SWEEP_NUMBERS or col.endswith(("_mean", "_std", "_min", "_max", "_t")):
            df[col] = pd.to_numeric(df[col].replace("", None), errors="coerce")
    return df


def load_sweep(path: str | Path) -> SweepData:
    path = Path(path)
    if not (path / "comparison.csv").is_file():
        raise RunLoadError(f"{path.name} n'est pas une comparaison de latences (comparison.csv absent)")
    return SweepData(path.name, path, _numeric_frame(path / "comparison.csv"), _numeric_frame(path / "aggregate.csv"))


def _read_csv(path: Path, dates: list[str], numbers: list[str]) -> pd.DataFrame:
    if not path.is_file():
        return pd.DataFrame()
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    for col in dates:
        if col in df:
            df[col] = pd.to_datetime(df[col].replace("", None), utc=True, format="ISO8601")
    for col in numbers:
        if col in df:
            df[col] = pd.to_numeric(df[col].replace("", None), errors="coerce")
    return df


def load_run(path: str | Path) -> RunData:
    path = Path(path)
    if not path.is_dir():
        raise RunLoadError(f"dossier introuvable : {path}")
    missing = [f for f in REQUIRED if not (path / f).is_file()]
    if missing:
        raise RunLoadError(f"{path.name} n'est pas un dossier de simulation (manque : {', '.join(missing)})")
    info = RunInfo(path.name, path, read_summary(path))
    frames = {key: _read_csv(path / fname, dates, nums) for key, (fname, dates, nums) in CSV_FILES.items()}
    journal = path / "journal.jsonl"
    lines = sum(1 for _ in journal.open(encoding="utf-8")) if journal.is_file() else 0
    return RunData(info, frames, lines)


def rejections_by_stage_reason(rejections: pd.DataFrame) -> pd.DataFrame:
    """Tableau (étape, raison, nombre), trié par nombre décroissant."""
    if rejections.empty:
        return pd.DataFrame(columns=["stage", "reason", "count"])
    out = rejections.groupby(["stage", "reason"]).size().reset_index(name="count")
    return out.sort_values(["count", "stage", "reason"], ascending=[False, True, True], ignore_index=True)
